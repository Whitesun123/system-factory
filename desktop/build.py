"""Build the Windows desktop program: a folder, a portable zip and a per-user installer. Run on Windows:

    python desktop/build.py [--no-installer] [--rehearsal]

Needs Python 3.11+ with pip, Node.js and Git. Everything else is downloaded once into build/cache and checked against the
hashes below. Nothing is installed on this machine. To sign, set SF_SIGN to a command with {file} in it."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP, OUT, CACHE = ROOT / "desktop", ROOT / "build" / "desktop", ROOT / "build" / "cache"
PAGE = ROOT / "build" / "page" / "dashboard"
NUGET = "https://api.nuget.org/v3-flatcontainer/{0}/{1}/{0}.{1}.nupkg"
PACKAGES = {
    "python": ("3.13.17", "dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5"),
    "microsoft.web.webview2": ("1.0.4443.33", "a570cb0767db31c525040c4f889aa32cedbd71ff92d5fc2e0e98b85f9530d44b"),
    "tools.innosetup": ("6.7.3", "f780898e402ff80612cc8d9fcb8c6e02932bd1cb4c900ffdaa31f9341cfb49f4")}
CODE = ("systemfactory", "evaluation", "demo", "sandbox", "models", "LICENSE")
UNUSED = ("include", "libs", "Lib/test", "Lib/idlelib", "Lib/tkinter", "Lib/turtledemo", "Lib/ensurepip", "Lib/site-packages",
          "DLLs/_tkinter.pyd", "DLLs/tcl86t.dll", "DLLs/tk86t.dll", "tcl")
CSC = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--no-installer", action="store_true", help="only the program folder")
    p.add_argument("--rehearsal", action="store_true", help="also an installer under another name, for desktop/rehearse.py")
    args = p.parse_args()
    if sys.platform != "win32":
        sys.exit("the desktop program is built on Windows")
    version = read_version()
    parts = {name: fetch(name, *pin) for name, pin in PACKAGES.items()}
    program = OUT / "System Factory"
    if program.exists():
        shutil.rmtree(program)
    runtime(parts["python"], program / "runtime")
    code(program / "app")
    window(parts["microsoft.web.webview2"], program, version)
    notices(parts, program)
    refuse_private_paths(program)
    if not args.no_installer:
        portable(program, version)
        installer(parts["tools.innosetup"], program, version, rehearsal=False)
        sums(version)
    if args.rehearsal:
        installer(parts["tools.innosetup"], program, version, rehearsal=True)
    print(f"built {program}")


def read_version() -> str:
    found = re.search(r'__version__ = "([^"]+)"', (ROOT / "systemfactory/__init__.py").read_text(encoding="utf-8"))
    if not found or not VERSION.fullmatch(found[1]):
        sys.exit("systemfactory/__init__.py has no usable version")
    return found[1]


def file_version(version: str) -> str:
    """Four numbers, as Windows wants them. A pre-release gets 0 at the end and the release 1, so that it counts as newer."""
    found = VERSION.fullmatch(version)
    assert found
    return ".".join([*found.groups()[:3], "0" if found[4] else "1"])  # type: ignore[list-item]


def fetch(name: str, version: str, sha256: str) -> Path:
    archive, folder = CACHE / f"{name}.{version}.nupkg", CACHE / f"{name}.{version}"
    if not archive.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        partial = archive.with_suffix(".partial")
        with urllib.request.urlopen(NUGET.format(name, version), timeout=120) as r, partial.open("wb") as f:
            shutil.copyfileobj(r, f)
        partial.replace(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != sha256:
        sys.exit(f"{archive} is not the expected file; delete it and look into it before building again")
    if folder.exists():
        shutil.rmtree(folder)
    with zipfile.ZipFile(archive) as z:
        z.extractall(folder)
    return folder


def runtime(package: Path, to: Path) -> None:
    """A whole Python, not a frozen program: workflows start it again to run tests."""
    shutil.copytree(package / "tools", to)
    for name in UNUSED:
        part = to / name
        if part.is_dir():
            shutil.rmtree(part)
        else:
            part.unlink(missing_ok=True)
    packages = to / "Lib" / "site-packages"
    run(sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-deps", "--no-compile",
        "--require-hashes", "--only-binary", ":all:", "--platform", "win_amd64", "--python-version", "3.13",
        "--target", packages, "-r", DESKTOP / "requirements.lock")
    shutil.rmtree(packages / "bin", ignore_errors=True)  # launchers with the builder's paths inside
    compile_all(to, to / "Lib")


def code(to: Path) -> None:
    """The tracked files, the built dashboard, and which revision they are."""
    forgotten = output("git", "ls-files", "--others", "--exclude-standard", "--", *CODE, "dashboard").strip()
    if forgotten:
        sys.exit(f"Git does not know these files, so they would be missing from the program (git add):\n{forgotten}")
    names = output("git", "ls-files", "-z", "--", *CODE).split("\0")
    for name in filter(None, names):
        target = to / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    page()
    shutil.copytree(PAGE / "dist", to / "dashboard/dist")
    record = {"revision": output("git", "rev-parse", "HEAD").strip(),
              "dirty": bool(output("git", "status", "--porcelain", "--untracked-files=normal").strip())}
    (to / "BUILD.json").write_text(json.dumps(record) + "\n", encoding="utf-8")
    compile_all(to.parent / "runtime", to / "systemfactory", to / "evaluation")


def page() -> None:
    """Built from the tracked files and the locked packages, in a folder of its own: what lies in dashboard/ is not used."""
    if PAGE.exists():
        shutil.rmtree(PAGE)
    for name in filter(None, output("git", "ls-files", "-z", "--", "dashboard").split("\0")):
        target = PAGE.parent / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    npm = shutil.which("npm") or sys.exit("npm was not found")
    run(npm, "ci", "--no-audit", "--no-fund", "--prefer-offline", cwd=PAGE)
    run(npm, "run", "build", cwd=PAGE)


def compile_all(python: Path, *folders: Path) -> None:
    # by content, not by time: unpacking changes times, and the program folder is not written to later
    # -B and -f: the files this Python would write for itself while it starts contain the folder of this computer
    run(python / "python.exe", "-B", "-m", "compileall", "-f", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
        "-s", python.parent, *folders)


def window(package: Path, to: Path, version: str) -> None:
    lib = package / "lib/net462"
    parts = [lib / "Microsoft.Web.WebView2.Core.dll", lib / "Microsoft.Web.WebView2.WinForms.dll",
             package / "runtimes/win-x64/native/WebView2Loader.dll"]
    for part in parts:
        shutil.copyfile(part, to / part.name)
    exe = to / "System Factory.exe"
    with tempfile.TemporaryDirectory() as folder:
        about = Path(folder) / "About.cs"
        about.write_text(f'''using System.Reflection;
[assembly: AssemblyTitle("System Factory")]
[assembly: AssemblyProduct("System Factory")]
[assembly: AssemblyCopyright("MIT License")]
[assembly: AssemblyVersion("{file_version(version)}")]
[assembly: AssemblyFileVersion("{file_version(version)}")]
[assembly: AssemblyInformationalVersion("{version}")]
''', encoding="utf-8")
        run(CSC, "/nologo", "/target:winexe", "/platform:x64", "/codepage:65001", "/warnaserror+", "/optimize+", f"/out:{exe}",
            f"/win32icon:{DESKTOP / 'icon.ico'}", f"/win32manifest:{DESKTOP / 'host/app.manifest'}", *[f"/r:{p}" for p in parts[:2]],
            "/r:System.Web.Extensions.dll", about, *sorted((DESKTOP / "host").glob("*.cs")))
    shutil.copyfile(DESKTOP / "icon.ico", to / "icon.ico")
    shutil.copyfile(ROOT / "LICENSE", to / "LICENSE")
    sign(exe)


def notices(parts: dict[str, Path], to: Path) -> None:
    """The licences of everything inside that is not System Factory."""
    found = [("Python", parts["python"] / "tools/LICENSE.txt"),
             ("Microsoft WebView2", parts["microsoft.web.webview2"] / "LICENSE.txt"),
             ("Microsoft WebView2, notices", parts["microsoft.web.webview2"] / "NOTICE.txt")]
    for info in sorted((to / "runtime/Lib/site-packages").glob("*.dist-info")):
        files = [f for f in sorted(info.rglob("*")) if f.is_file() and re.match(r"(?i)(licen[cs]e|copying|notice)", f.name)]
        if not files:
            sys.exit(f"no licence text for {info.name}")
        found += [(info.name.removesuffix(".dist-info"), f) for f in files]
    npm = shutil.which("npm") or sys.exit("npm was not found")
    listed = output(npm, "ls", "--omit=dev", "--all", "--parseable", cwd=PAGE).splitlines()[1:]
    texts = [f"{'=' * 80}\n{name}\n{'=' * 80}\n{f.read_text(encoding='utf-8', errors='replace').strip()}\n" for name, f in found]
    for folder in sorted({Path(line) for line in listed if line.strip()}):
        package = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        files = [f for f in sorted(folder.iterdir()) if f.is_file() and re.match(r"(?i)(licen[cs]e|copying|notice)", f.name)]
        body = "\n\n".join(f.read_text(encoding="utf-8", errors="replace").strip() for f in files)
        if not body and not package.get("license"):
            sys.exit(f"no licence for {package['name']}")
        texts.append(f"{'=' * 80}\n{package['name']} {package['version']}\n{'=' * 80}\n{body or 'License: ' + str(package['license'])}\n")
    (to / "THIRD-PARTY-NOTICES.txt").write_text("\n".join(texts), encoding="utf-8")


def refuse_private_paths(program: Path) -> None:
    """What people download must not name folders of the computer it was built on."""
    names = {form.lower().encode() for place in (ROOT, Path.home()) for form in (str(place), place.as_posix())}
    found = [str(f) for f in program.rglob("*") if f.is_file() and any(n in f.read_bytes().lower() for n in names)]
    if found:
        sys.exit("these files contain a folder of this computer:\n" + "\n".join(found[:20]))


def portable(program: Path, version: str) -> None:
    target = OUT / f"SystemFactory-{version}-portable.zip"
    marker = "This copy keeps its settings and data in this folder. Delete this file and it uses your user profile instead.\n"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(program.rglob("*")):
            if f.is_file():
                z.write(f, Path(program.name) / f.relative_to(program))
        z.writestr(f"{program.name}/portable.txt", marker)


def installer(package: Path, program: Path, version: str, *, rehearsal: bool) -> None:
    name = f"SystemFactory-{version}-{'rehearsal' if rehearsal else 'setup'}"
    signing = signing_command().replace("$", "$$").replace('"', "$q").replace("{file}", "$f")
    run(package / "tools/ISCC.exe", "/Qp", f"/DVersion={version}", f"/DFileVersion={file_version(version)}", f"/DSource={program}",
        f"/DOut={OUT}", f"/DName={name}", *(["/DRehearsal"] if rehearsal else []),
        *(["/DSign", f"/Ssf={signing}"] if signing else []), DESKTOP / "installer.iss")


def sign(file: Path) -> None:
    command = signing_command()
    if not command:
        print("not signed: SF_SIGN is not set")
        return
    code = subprocess.run(command.replace("{file}", f'"{file}"')).returncode
    if code:
        sys.exit(f"signing failed with code {code}")  # without the command, which may hold a password


def signing_command() -> str:
    command = os.environ.get("SF_SIGN", "").replace('"{file}"', "{file}")  # the quotes are added where it is used
    if command and "{file}" not in command:
        sys.exit("SF_SIGN must contain {file}")
    return command


def sums(version: str) -> None:
    files = [OUT / f"SystemFactory-{version}-{kind}" for kind in ("setup.exe", "portable.zip")]
    lines = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}" for f in files]
    (OUT / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))


def run(*argv: object, cwd: Path = ROOT) -> None:
    done = subprocess.run([str(a) for a in argv], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        sys.exit(f"{Path(str(argv[0])).name} failed:\n{done.stdout[-4000:]}{done.stderr[-4000:]}")


def output(*argv: object, cwd: Path = ROOT) -> str:
    return subprocess.run([str(a) for a in argv], cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=True).stdout


if __name__ == "__main__":
    main()
