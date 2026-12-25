"""Command line interface: python -m systemfactory <command>."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import projects
from .config import Settings, runtime_info
from .demo import SAMPLES, init_demo_repo
from .orchestrator import Orchestrator, Worker
from .redaction import safe
from .v2.config.load import ConfigError
from .v2.config.load import load as load_config


def _fmt_time(ts: float | None) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts)) if ts else "-"


def _parse_faults(items: list[str]) -> dict:
    faults = {}
    for item in items or []:
        step, _, n = item.partition("=")
        faults[step] = int(n or 1)
    return faults


def print_status(orch: Orchestrator) -> None:
    rows = safe(orch.store.list_workflows())  # everything printed goes through the shared safe projection (M4)
    print(f"{'ID':>3}  {'STATE':<18} {'KIND':<8} {'STEP':<12} {'ATT':>3}  TITLE")
    for w in reversed(rows):
        print(f"{w['id']:>3}  {w['state']:<18} {w['kind'] or '-':<8} {w['current_step'] or '-':<12} "
              f"{w['total_attempts']:>3}  {w['issue_title'][:60]}")


def print_detail(orch: Orchestrator, wf_id: int) -> None:
    from .evidence import review_view
    raw = orch.store.get_workflow(wf_id)
    if not raw:
        sys.exit(f"workflow {wf_id} not found")
    wf = safe(raw)
    print(f"Workflow {wf_id}: {wf['issue_title']}\n  state={wf['state']} kind={wf['kind']} branch={wf['branch']}")
    if wf["error"]:
        print(f"  error: {wf['error']}")
    print(f"  usage: {json.dumps(wf['usage'])}")
    art = wf["data"].get("artifact")
    if art:
        pinned = (f"{art['base_commit'][:10]}..{(art.get('candidate_commit') or '?')[:10]}"
                  if art.get("base_commit") else f"draft {art.get('draft_sha256', '')[:12]}")
        print(f"  artifact for review: {art['sha256']} ({pinned}, decision version {art.get('decision_version')})")
        view = review_view(raw, orch.store.get_evidence(wf_id), orch.settings.data_dir)
        if view:
            print("  Frozen proposal and gate (sanitized view)")
            print(view["content"] or "")
            print(view["gate"] or "")
            for problem in view["problems"]:
                print(f"  Cannot verify proposal: {problem}")
    print("\nSteps:")
    for s in safe(orch.store.get_steps(wf_id)):
        print(f"  {s['seq']:>2}. {s['name']:<13} {s['status']:<10} attempts={s['attempts']}"
              + (f"  ({s['error'][:90]})" if s["error"] else ""))
    print("\nEvents:")
    for e in safe(orch.store.get_events(wf_id)):
        print(f"  {_fmt_time(e['ts'])} [{e['level']:<7}] {e['actor']:<14} {e['message'][:140]}")
    its = safe(orch.store.get_iterations(wf_id))
    if its:
        print("\nImplementation-loop iterations:")
        for it in its:
            patch = it["patch"] or {}
            print(f"  #{it['n']} {it['status']:<10} blocking={it['blocking_count']} fp={(it['fingerprint'] or '-')[:10]}"
                  f"  {patch.get('mutation', '-')}  ({patch.get('strategy', '-')})")
            for r in safe(orch.store.get_reviews(wf_id, it["n"])):
                print(f"       reviewer {r['reviewer']:<16} {r['verdict']:<16} {r['provider']}/{r['model']}"
                      f"{' [SIMULATED]' if r['simulated'] else ''}  findings={len(r['findings'])}")
            if it["decision_reason"]:
                print(f"       -> {it['decision_reason']}")
    print("\nEvidence:")
    for ev in safe(orch.store.get_evidence(wf_id)):
        print(f"  - [{ev['step']}] {ev['kind']}: {ev['title']}")


def _print_ledger(orch: Orchestrator, wf_id: int) -> None:
    from .ledger import Ledger
    ledger = Ledger(orch.store)
    committed = ledger.committed(wf_id)
    print(f"Workflow {wf_id}: committed {committed.tokens} tokens ({committed.reserved_tokens} held), "
          f"{committed.microusd} micro-USD")
    for e in safe(ledger.entries(wf_id)):
        print(f"  {e['call_id']:<48} {e['status']:<10} reserved {e['reserved_tokens']} tok / "
              f"{e['reserved_microusd']} uUSD; reported in/out {e['input_tokens']}/{e['output_tokens']}, "
              f"cost {e['cost_microusd']}")
    for r in safe(ledger.resolutions(wf_id)):
        print(f"  resolution {r['id']} by {r['actor']}: {r['call_id']} ({r['reason']}; evidence {r['evidence']})")


def _db_command(settings: Settings, args: argparse.Namespace) -> None:
    """Operates on the database file without migrating it (status) or only as asked (backup, restore)."""
    from . import migrations
    db = settings.db_path
    if args.action == "status":
        if not db.exists():
            print(f"no database at {db}")
            return
        print(json.dumps(migrations.status(db), indent=2))
    elif args.action == "backup":
        print(f"verified backup written to {migrations.backup(db)}")
    elif args.action == "prune":
        if not args.keep:
            sys.exit("prune needs --keep N (there is no default retention policy; the owner chooses it)")
        plan = migrations.plan_prune(db, keep=args.keep, older_than_days=args.older_than_days)
        plan.pop("_paths")
        if not args.yes:
            print(json.dumps({"preview": True, **plan}, indent=2))
            print("nothing deleted; re-run with --yes to delete the listed backups")
            return
        print(json.dumps({"preview": False, **migrations.prune(db, keep=args.keep,
                                                                 older_than_days=args.older_than_days)}, indent=2))
    else:
        if not args.source:
            sys.exit("restore needs --from <backup file>")
        if not args.yes:
            sys.exit("restore replaces the database; stop every System Factory process, then re-run with --yes")
        try:
            aside = migrations.restore(Path(args.source), db, force=args.force)
        except migrations.RestoreRefused as e:
            sys.exit(f"restore refused: {e}")
        print(f"restored {db} from {args.source} (staged, verified and migrated to schema {migrations.LATEST}; "
              f"every lease fenced); the previous database was saved to {aside}")


def _own_project(settings: Settings, args: argparse.Namespace) -> None:
    from . import own_projects
    try:
        if args.cmd == "remove-project":
            own_projects.remove(settings, args.name)
            print(f"{args.name} is no longer offered; its copy and workflows stay")
            return
        folder = str(args.folder.resolve())
        found = own_projects.look(settings, folder, args.name)
        for line in found["left_out"]:
            print(f"left out: {line}")
        for name in found["suspicious"]:
            print(f"would be copied, but it seems to hold a key: {name}")
        if found["suspicious"] and not args.yes:
            sys.exit("not added: look at those files first, then repeat with --yes")
        entry = own_projects.add(settings, folder, args.name, found["seen"])
        print(f"{entry.id}: {entry.summary}")
    except own_projects.FAILURES as e:
        sys.exit(f"nothing changed: {e}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="systemfactory", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("init-demo", help="create the repositories of the registered projects")
    sp.add_argument("--project", choices=list(projects.PROJECTS), help="only this one")
    sp.add_argument("--force", action="store_true",
                    help=f"recreate one project's repository and its worktrees (default: {projects.DEFAULT})")
    sp = sub.add_parser("add-project", help="copy a Python project of yours into the data folder and offer it for work; again "
                                            "for the same folder: update the copy")
    sp.add_argument("folder", type=Path)
    sp.add_argument("--name", default="", help="default: made from the folder's name")
    sp.add_argument("--yes", action="store_true", help="also copy files that seem to hold a key")
    sp = sub.add_parser("remove-project", help="no longer offer an added project; its copy and workflows stay")
    sp.add_argument("name")
    sub.add_parser("projects", help="list the registered projects, their pinned base commits and sample tasks")
    sp = sub.add_parser("submit", help="submit an issue")
    sp.add_argument("--sample", choices=sorted(projects.sample_keys()))
    sp.add_argument("--project", help="with --title: the project to work on (see `projects`)")
    sp.add_argument("--title")
    sp.add_argument("--body", default="")
    sp.add_argument("--fault", action="append", metavar="STEP=N",
                    help="inject N transient failures into STEP (demo of retries)")
    sp.add_argument("--throttle-ms", type=int, default=0, help="slow repair candidates (makes cancellation visible)")
    sp.add_argument("--coder", choices=["simulated-repair", "simulated-stubborn"], default="simulated-repair",
                    help="simulated-stubborn is a labelled test double that ignores review feedback")
    sp.add_argument("--reviewers", help="comma-separated reviewer adapters (default: settings / SF_REVIEWERS)")
    sp.add_argument("--max-iterations", type=int)
    sp.add_argument("--runtime", choices=["simulated", "ollama"], help="default: SF_RUNTIME or simulated")
    sp.add_argument("--config", metavar="FILE", help="v2 configuration: decides runtime, models, limits and data policy "
                                                     "(not with --runtime, --reviewers, --coder or --max-iterations)")
    sp.add_argument("--no-coder-feedback", action="store_true",
                    help="ablation: withhold review feedback from the coder (demonstrates stall detection)")
    sp.add_argument("--held-back", metavar="FILE", help="makes this a feature: a text file with `>>>` checks that no agent "
                                                        "is shown (needs --config and examples in --body)")
    sub.add_parser("run", help="process queued workflows until idle")
    sub.add_parser("status", help="list workflows")
    sp = sub.add_parser("show", help="show one workflow in detail")
    sp.add_argument("id", type=int)
    for name in ("approve", "reject"):
        sp = sub.add_parser(name)
        sp.add_argument("id", type=int)
        sp.add_argument("--by", required=True, help="name of the human approver")
        sp.add_argument("--comment", default="")
        sp.add_argument("--artifact", default=None, metavar="SHA256",
                        help="digest (or its first 12+ characters) of the artifact you reviewed, as `show` prints it; "
                             "required to approve, refused if it is no longer the current proposal")
    for name in ("cancel", "retry"):
        sp = sub.add_parser(name)
        sp.add_argument("id", type=int)
    sp = sub.add_parser("recover", help="take a RUNNING workflow back from a worker that is gone (explicit takeover)")
    sp.add_argument("id", type=int)
    sp.add_argument("--by", required=True, help="name of the operator")
    sp.add_argument("--force", action="store_true", help="also fence out a worker whose lease has not expired")
    sp = sub.add_parser("ledger", help="list a workflow's model-spend ledger and its audited resolutions")
    sp.add_argument("id", type=int)
    sp = sub.add_parser("ledger-resolve", help="record an audited resolution of an uncertain ledger entry")
    sp.add_argument("call_id")
    sp.add_argument("--by", required=True, help="name of the operator")
    sp.add_argument("--outcome", required=True, choices=["settled", "unsent"])
    sp.add_argument("--reason", required=True)
    sp.add_argument("--evidence", required=True, help="reference to what supports it (provider console, ticket)")
    sp.add_argument("--input-tokens", type=int)
    sp.add_argument("--output-tokens", type=int)
    sp.add_argument("--cost-usd", help="exact decimal amount the provider charged")
    sp = sub.add_parser("serve", help="run API + dashboard + background worker")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--config", type=Path, help="v2 configuration used for chat and for configured workflows")
    sp.add_argument("--demo", action="store_true", help="open the dashboard on the labelled demonstration")
    sub.add_parser("demo", help="init demo repo, submit every sample issue, run, and summarise")
    sub.add_parser("runtime", help="show which agent runtime is active and which providers are reachable")
    sp = sub.add_parser("db", help="database schema status, verified backup, or offline restore")
    sp.add_argument("action", choices=["status", "backup", "restore", "prune"])
    sp.add_argument("--from", dest="source", help="backup file to restore")
    sp.add_argument("--yes", action="store_true",
                    help="confirm restore or pruning (restore: stop every System Factory process first)")
    sp.add_argument("--force", action="store_true", help="restore even though a worker still holds a lease")
    sp.add_argument("--keep", type=int, help="prune: keep at least this many newest backups (required)")
    sp.add_argument("--older-than-days", type=float, help="prune: only delete backups older than this")
    sp = sub.add_parser("config", help="check a v2 configuration, preview the v1 settings as one, or ask its "
                                       "providers what they offer")
    sp.add_argument("action", choices=["check", "legacy", "discover"])
    sp.add_argument("file", nargs="?", help="configuration file (check, discover)")
    sp.add_argument("--max-output-tokens", type=int, help="legacy: the output limit v1 never stated")
    sp = sub.add_parser("device", help="show the GPU and the local generation slot, or clear an uncertain call")
    sp.add_argument("action", choices=["status", "release"])
    sp.add_argument("--by", help="release: who checked the model server")
    sp.add_argument("--reason", help="release: how you know that the earlier call has stopped")
    sp = sub.add_parser("models", help="show, load or unload the models of the providers a configuration lets System "
                        "Factory manage")
    sp.add_argument("action", choices=["status", "load", "unload"])
    sp.add_argument("--config", type=Path, required=True, metavar="FILE")
    sp.add_argument("--role", help="load: the role whose model is loaded")
    sp = sub.add_parser("model-facts", help="read the architecture of a model from its file header (the weights are not "
                                            "loaded) and store it under the name the configuration uses")
    sp.add_argument("file", type=Path)
    sp.add_argument("--model", required=True, help="the model name used in the configuration")
    sp.add_argument("--provider", help="the provider id; needed when two providers serve this model name")
    sp = sub.add_parser("export", help="write a sanitized evidence package for a workflow")
    sp.add_argument("id", type=int)
    sp.add_argument("--out", help="output directory (default: <data>/evidence/wf-<id>)")
    from .v2.evaluation.command import add_parser as add_evaluate
    add_evaluate(sub)
    from .desktop import add_parser as add_desktop
    add_desktop(sub)
    args = p.parse_args(argv)
    reconfigure = getattr(sys.stdout, "reconfigure", None)  # absent when stdout is redirected to a non-TTY wrapper
    if reconfigure is not None:
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except ValueError:
            pass

    settings = Settings.from_env()
    if args.cmd == "desktop":
        from .desktop import run as run_desktop
        sys.exit(run_desktop(settings, args))
    if args.cmd == "serve":
        import uvicorn
        from .api import create_app
        if args.host not in ("127.0.0.1", "localhost"):
            print("WARNING: the API has no authentication; binding beyond localhost is not recommended.")
        try:
            config = load_config(args.config) if args.config else None
        except ConfigError as e:
            sys.exit(str(e))
        print(f"Dashboard: http://{args.host}:{args.port}/app/{'?mode=demo' if args.demo else ''}   "
              f"classic: http://{args.host}:{args.port}/", flush=True)
        app = create_app(settings, config=config, config_path=args.config, demo=args.demo)

        class Server(uvicorn.Server):
            def handle_exit(self, sig, frame) -> None:
                app.state.stream_closing.set()  # an open event stream never ends by itself
                super().handle_exit(sig, frame)

        Server(uvicorn.Config(app, host=args.host, port=args.port, log_level="warning",
                              timeout_graceful_shutdown=3)).run()
        return
    if args.cmd == "init-demo":
        if args.force or args.project:
            print(projects.create(settings, projects.PROJECTS[args.project or projects.DEFAULT], force=args.force))
        else:
            print("\n".join(projects.create_all(settings)))
        return
    if args.cmd in ("add-project", "remove-project"):
        _own_project(settings, args)
        return
    if args.cmd == "projects":
        for project in projects.known(settings).values():
            print(f"{project.id}: {project.summary}\n  base {project.base_commit[:10]}, image {project.image}, "
                  f"tests: python {' '.join(project.test_command)}\n  samples: {', '.join(project.samples) or 'none'}")
        return
    if args.cmd == "runtime":
        print(json.dumps(runtime_info(settings), indent=2))
        return

    if args.cmd == "db":
        _db_command(settings, args)
        return

    if args.cmd == "model-facts":
        from .v2.resources import model_facts
        try:
            facts = model_facts.read_basalt(args.file, args.model, args.provider)
            model_facts.save(facts, settings.data_dir)
        except (ValueError, OSError) as e:
            sys.exit(f"not stored: {e}")
        print(facts.model_dump_json(indent=2, exclude_none=True))
        return
    if args.cmd == "device":
        from .v2.resources.command import run as run_device
        raise SystemExit(run_device(args.action, args.by, args.reason))
    if args.cmd == "models":
        from .v2.resources.model_command import run as run_models
        raise SystemExit(run_models(args.action, args.config, args.role))
    if args.cmd == "config":
        from .v2.config.command import run as config_command
        sys.exit(config_command(args.action, args.file, settings, args.max_output_tokens))

    if args.cmd == "evaluate":
        from .v2.evaluation.command import run as run_evaluate
        sys.exit(run_evaluate(args, settings))

    orch = Orchestrator(settings)
    if args.cmd == "submit":
        if args.sample:
            project, s = projects.sample(args.sample)
            if args.project not in (None, project.id):
                sys.exit(f"sample {args.sample} belongs to project {project.id}")
            args.project = project.id
            title, body, source = s["title"], s["body"], f"sample:{args.sample}"
        elif args.title:
            title, body, source = args.title, args.body, "cli"
        else:
            sys.exit("provide --sample or --title")
        options: dict = {"faults": _parse_faults(args.fault), "throttle_ms": args.throttle_ms}
        if args.coder != "simulated-repair":
            options["coder"] = args.coder
        if args.no_coder_feedback:
            options["coder_feedback"] = False
        if args.reviewers:
            options["reviewers"] = [r.strip() for r in args.reviewers.split(",") if r.strip()]
        budget = {"max_iterations": args.max_iterations} if args.max_iterations else None
        try:
            wf_id = orch.submit(title, body, project=args.project, source=source, options=options, budget=budget, runtime=args.runtime,
                                config=load_config(Path(args.config)) if args.config else None,
                                held_back=Path(args.held_back).read_text(encoding="utf-8-sig") if args.held_back else None)
        except (ValueError, OSError) as e:
            sys.exit(f"not submitted: {e}")
        print(f"submitted workflow {wf_id}")
    elif args.cmd == "run":
        done = Worker(orch).run_until_idle()
        print(f"processed workflows: {done}")
        print_status(orch)
    elif args.cmd == "status":
        print_status(orch)
    elif args.cmd == "show":
        print_detail(orch, args.id)
    elif args.cmd in ("approve", "reject"):
        if args.cmd == "approve":
            orch.approve(args.id, args.by, args.comment, args.artifact, require_binding=True)
        else:
            orch.reject(args.id, args.by, args.comment, args.artifact)
        print(f"workflow {args.id}: {orch.store.workflow(args.id)['state']}")
    elif args.cmd == "cancel":
        orch.cancel(args.id)
        print(f"workflow {args.id}: {orch.store.workflow(args.id)['state']}")
    elif args.cmd == "retry":
        record = orch.retry(args.id)
        for key, change in record["budget_delta"].items():
            print(f"budget {key}: {change['before']} -> {change['after']}")
        committed = record["committed"]
        print(f"token and cost limits unchanged; committed {committed['tokens']} tokens, "
              f"{committed['microusd']} micro-USD")
        print(f"workflow {args.id}: {orch.store.workflow(args.id)['state']}")
    elif args.cmd == "recover":
        print(f"workflow {args.id}: {orch.recover(args.id, args.by, force=args.force)}")
    elif args.cmd == "ledger":
        _print_ledger(orch, args.id)
    elif args.cmd == "ledger-resolve":
        from .ledger import Ledger, LedgerConflict, debit_microusd
        try:
            row = Ledger(orch.store).resolve(
                args.call_id, actor=args.by, reason=args.reason, evidence=args.evidence, outcome=args.outcome,
                input_tokens=args.input_tokens, output_tokens=args.output_tokens,
                cost_microusd=debit_microusd(args.cost_usd) if args.cost_usd is not None else None)
        except (LedgerConflict, KeyError, ValueError) as e:
            sys.exit(f"resolution refused: {e}")
        print(safe(f"resolution {row['id']} recorded: {row['before']} -> {row['after']}"))
    elif args.cmd == "export":
        from .evidence import export
        print(f"evidence written to {export(orch, args.id, args.out)}")
    elif args.cmd == "demo":
        print(init_demo_repo(settings))
        info = runtime_info(settings, probe_ollama=False)
        print(f"runtime: {info['mode']} - {info['description']}\n")
        ids = {}
        for key, s in SAMPLES.items():
            ids[key] = orch.submit(s["title"], s["body"], source=f"sample:{key}")
        ids["fault"] = orch.submit(SAMPLES["shipping"]["title"] + " (with injected fault)",
                                   SAMPLES["shipping"]["body"], source="sample:shipping+fault",
                                   options={"faults": {"reproduce": 1}})
        ids["stubborn"] = orch.submit(SAMPLES["bulk"]["title"] + " (stubborn coder test double)",
                                      SAMPLES["bulk"]["body"], source="sample:bulk+stubborn",
                                      options={"coder": "simulated-stubborn"})
        t0 = time.time()
        Worker(orch).run_until_idle()
        print(f"ran {len(ids)} workflows in {time.time() - t0:.1f}s\n")
        print_status(orch)


if __name__ == "__main__":
    main()
