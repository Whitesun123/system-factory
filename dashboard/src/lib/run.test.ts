import { describe, expect, it } from "vitest";
import { aRun, span } from "./fixtures";
import { lastCall, range, segments, spanFailed, stateAt } from "./run";

describe("stateAt", () => {
  it("shows nothing that happened later than the moment", () => {
    const run = aRun({ state: "awaiting_approval", updated_at: 200, finished_at: 200, messages: [{ id: "m", from: "controller", to: "coder", at: 110, kind: "task", label: "" }],
      reviews: [{ id: 1, at: 150, iteration: 1, agent: "reviewer:a", verdict: "approve", summary: "", model: null, simulated: 1, findings: [] }],
      iterations: [{ n: 1, status: "passed", commit: null, decision: "pass", reason: "r", blocking: 0, started_at: 110, finished_at: 160, summary: null, checks: [{ name: "c", ok: true, note: null }], feedback: [{ title: "f", severity: "blocking", file: null, sources: null, probe: null, id: "F1", line: null, states: [], check_ids: [] }] }] });
    const early = stateAt(run, 120);
    expect([early.state, early.reviews.length, early.iterations[0]!.decision, early.iterations[0]!.feedback, early.iterations[0]!.checks]).toEqual(["running", 0, null, [], []]);
    expect(stateAt(run, 105).iterations).toEqual([]);
    expect(stateAt(run, 105).byId.has("coder#1")).toBe(false);
    expect(stateAt(run, 200).iterations[0]!.decision).toBe("pass");
    expect(stateAt(run, 200).state).toBe("awaiting_approval");
  });

  it("shows a reviewer at work until its review is recorded", () => {
    const run = aRun({ spans: [span("review", "panel", "step", 120, null, "running", { iteration: 1 })] });
    expect(stateAt(run, 125).byId.get("reviewer:a")!.activity).toBe("reviewing");
    expect(stateAt(run, 119).byId.get("reviewer:a")!.activity).toBe("idle");
  });

  it("does not show a real reviewer at work before its turn", () => {
    const base = aRun({ spans: [span("review", "panel", "step", 120, null, "running", { iteration: 1 }), span("c", "reviewer:a", "call", 122, 125)] });
    const run = { ...base, agents: base.agents.map((a) => (a.kind === "reviewer" ? { ...a, execution: "real-local" } : a)) };
    expect(stateAt(run, 121).byId.get("reviewer:a")!.activity).toBe("idle");
    expect(stateAt(run, 126).byId.get("reviewer:a")!.activity).toBe("reviewing"); // answered, its checks still run
  });

  it("does not add up tokens when a call did not report them", () => {
    const known = span("c1", "coder", "call", 110, 120, "ok", { detail: { input_tokens: 5, output_tokens: 6 } });
    expect(stateAt(aRun({ spans: [known] }), 130).tokens).toBe(11);
    expect(stateAt(aRun({ spans: [known, span("c2", "coder", "call", 120, 125, "timeout")] }), 130).tokens).toBeNull();
    expect(stateAt(aRun({ spans: [known] }), 115).tokens).toBe(0);
  });

  it("distinguishes waiting for the GPU from generating", () => {
    const at = (status: string) => stateAt(aRun({ spans: [span("x", "coder", "call", 110, null, status)] }), 112).byId.get("coder")!.activity;
    expect([at("waiting"), at("inference")]).toEqual(["waiting", "inference"]);
  });
});

describe("segments", () => {
  it("splits a call only where durations were reported", () => {
    const call = span("c", "coder", "call", 10, 20, "ok", { detail: { queue_seconds: 2, load_seconds: 3 } });
    expect(segments(call, undefined, 30).map((s) => [s.kind, s.start, s.end])).toEqual([["waiting", 10, 12], ["loading", 12, 15], ["inference", 15, 20]]);
    expect(segments(call, undefined, 13).map((s) => s.kind)).toEqual(["waiting", "loading"]);
    expect(segments({ ...call, detail: {} }, undefined, 30).map((s) => s.kind)).toEqual(["inference"]);
  });

  it("ends the loading of a managed model when its request was sent, not after the load time alone", () => {
    // 2 s in the queue, 8 s for the unload of another model, 5 s for the load
    const call = span("c", "coder", "call", 10, 30, "ok", { detail: { queue_seconds: 2, load_seconds: 5, sent_seconds: 15, managed: true } });
    expect(segments(call, undefined, 40).map((s) => [s.kind, s.start, s.end])).toEqual([["waiting", 10, 12], ["loading", 12, 25], ["inference", 25, 30]]);
    const kept = { ...call, detail: { queue_seconds: 2, load_seconds: 0, sent_seconds: 2.1, managed: true } };
    expect(segments(kept, undefined, 40).map((s) => s.kind)).toEqual(["waiting", "inference"]);
  });
});

it("replays a wait for a person and a pause as what they were", () => {
  const run = aRun({ state: "approved", updated_at: 300, finished_at: 300, spans: [span("coding", "coder", "step", 101, 110), span("approval", "coder", "wait", 150, 300, "decided")] });
  expect([105, 130, 200, 300].map((t) => stateAt(run, t).state)).toEqual(["running", "not_running", "awaiting_approval", "approved"]);
});

it("treats an unsuccessful call as failed, and the reproduction test as expected to fail", () => {
  expect(spanFailed(span("c", "coder", "call", 1, 2, "timeout"))).toBe(true);
  expect(spanFailed(span("tests/test_issue_1.py", "reproduce", "test", 1, 2, "failed"))).toBe(false);
  expect(spanFailed(span("suite", "reproduce", "test", 1, 2, "failed"))).toBe(true);
});

it("extends the range only while the run can change", () => {
  expect(range(aRun(), 500)).toEqual([100, 500]);
  expect(range(aRun({ state: "approved", finished_at: 180 }), 500)).toEqual([100, 180]);
});

it("finds the last finished call", () => {
  const run = aRun({ spans: [span("a", "coder", "call", 1, 5, "ok"), span("b", "coder", "call", 2, 4, "ok"), span("c", "coder", "call", 6, null, "inference")] });
  expect(lastCall(stateAt(run, 10))!.id).toBe("a");
});
