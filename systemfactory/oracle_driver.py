"""Oracle driver: evaluates a hidden oracle without running candidate code in the evaluating process.

Run as `python -I oracle_driver.py` inside the execution backend, with the candidate worktree as the working directory
and the oracle source in the SF_ORACLE environment variable (removed before the candidate process starts; argv would
be readable by the candidate through /proc). The parent process (this file, isolated mode: no PYTHONPATH, no working directory on sys.path)
executes the oracle. Modules the trusted interpreter cannot import itself are candidate modules: they are proxies whose
attribute reads and calls are forwarded to a child process (`--child`) that imports the candidate. Only top-level
modules and packages present in the worktree are proxied, so optional standard-library probes keep failing normally. The child returns
only plain data (None, bool, int, float, str, bytes, list, tuple, dict, set, frozenset), which the parent rebuilds from
JSON before the oracle compares it. A candidate therefore cannot return objects with forged comparison methods, and
cannot end the evaluation early: completion is this process reaching its last statement, reported by exit code.

Exit codes: 0 every oracle statement ran and passed; 10 the oracle raised (specification violated); 11 the candidate
returned a value the oracle cannot verify (also a violation); 12 inconclusive (the child vanished, the channel broke,
or the oracle needed something this driver cannot transport). Text on stdout and stderr is diagnostic only: the child
shares stderr, so it can forge text but not the exit code. The parent marks itself non-dumpable on Linux so a
same-user child cannot attach to it or reopen its descriptors through /proc.
"""
from __future__ import annotations

import sys

EXIT_PASSED, EXIT_VIOLATED, EXIT_UNVERIFIABLE, EXIT_INCONCLUSIVE = 0, 10, 11, 12
ORACLE_ENV = "SF_ORACLE"
MAX_LINE = 4 * 1024 * 1024
MAX_DEPTH = 64
MAX_MESSAGE = 2000
PLAIN = (type(None), bool, int, float, str)


class Unencodable(Exception):
    """A value outside the plain-data subset."""


class ProtocolViolation(Exception):
    """A malformed message on the oracle channel."""


class DriverStop(BaseException):
    """Ends the evaluation; a BaseException so oracle `except Exception` clauses cannot swallow it."""

    def __init__(self, code: int, reason: str):
        super().__init__(reason)
        self.code, self.reason = code, reason


class CandidateError(Exception):
    """A candidate exception with no builtin equivalent."""


def encode(value: object, depth: int = 0) -> object:
    if depth > MAX_DEPTH:
        raise Unencodable("nesting too deep")
    kind = type(value)
    if kind in PLAIN:
        return value
    if kind in (list, tuple, set, frozenset):
        items = [encode(v, depth + 1) for v in value]  # type: ignore[attr-defined]
        return items if kind is list else {kind.__name__: items}
    if kind is dict:
        return {"dict": [[encode(k, depth + 1), encode(v, depth + 1)] for k, v in value.items()]}  # type: ignore[attr-defined]
    if kind is bytes:
        return {"bytes": value.hex()}  # type: ignore[attr-defined]
    raise Unencodable(f"{kind.__module__}.{kind.__qualname__}")


def decode(data: object, depth: int = 0) -> object:
    if depth > MAX_DEPTH:
        raise ProtocolViolation("nesting too deep")
    if type(data) in PLAIN:
        return data
    if type(data) is list:
        return [decode(v, depth + 1) for v in data]
    if type(data) is not dict or len(data) != 1:
        raise ProtocolViolation(f"unexpected value shape {type(data).__name__}")
    ((tag, body),) = data.items()
    try:
        if tag == "bytes" and type(body) is str:
            return bytes.fromhex(body)
        if type(body) is not list:
            raise ProtocolViolation(f"tag {tag!r} needs a list")
        if tag == "tuple":
            return tuple(decode(v, depth + 1) for v in body)
        if tag == "set":
            return {decode(v, depth + 1) for v in body}
        if tag == "frozenset":
            return frozenset(decode(v, depth + 1) for v in body)
        if tag == "dict":
            pairs = [p for p in body if type(p) is list and len(p) == 2]
            if len(pairs) != len(body):
                raise ProtocolViolation("dict entries must be pairs")
            return {decode(k, depth + 1): decode(v, depth + 1) for k, v in pairs}
    except (TypeError, ValueError) as e:  # unhashable key, bad hex
        raise ProtocolViolation(str(e)) from e
    raise ProtocolViolation(f"unknown tag {tag!r}")


def rebuild_exception(info: object) -> Exception:
    """A builtin exception for a candidate exception: the first builtin Exception class in its reported MRO."""
    import builtins
    names = info.get("mro") if isinstance(info, dict) else None
    message = str(info.get("message", ""))[:MAX_MESSAGE] if isinstance(info, dict) else ""
    for name in names if isinstance(names, list) else []:
        cls = getattr(builtins, name, None) if isinstance(name, str) else None
        if (isinstance(cls, type) and issubclass(cls, Exception)
                and not issubclass(cls, (StopIteration, StopAsyncIteration))):
            try:
                return cls(message)
            except Exception:  # noqa: BLE001  builtin with a different constructor: try the next base
                continue
    return CandidateError(message)


# ---- parent (trusted) side -----------------------------------------------------------------------------------------
class Channel:
    def __init__(self, child):
        self.child = child
        self.failure: DriverStop | None = None
        self.next_id = 0

    def stop(self, code: int, reason: str) -> DriverStop:
        self.failure = self.failure or DriverStop(code, reason)
        return self.failure

    def request(self, message: dict) -> dict:
        if self.failure:
            raise self.failure
        import json
        self.next_id += 1
        message = {**message, "id": self.next_id}
        try:
            self.child.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
            self.child.stdin.flush()
            line = self.child.stdout.readline(MAX_LINE)
        except OSError as e:
            raise self.stop(EXIT_INCONCLUSIVE, f"candidate process unreachable: {e}") from None
        if not line:
            raise self.stop(EXIT_INCONCLUSIVE, f"candidate process ended during the oracle "
                                               f"(exit {self.child.poll()})")
        if not line.endswith(b"\n"):
            raise self.stop(EXIT_INCONCLUSIVE, "oversized reply from the candidate process")
        try:
            reply = json.loads(line)
        except (ValueError, RecursionError, MemoryError):
            raise self.stop(EXIT_INCONCLUSIVE, "malformed reply from the candidate process") from None
        if not isinstance(reply, dict) or reply.pop("id", None) != self.next_id or len(reply) != 1:
            raise self.stop(EXIT_INCONCLUSIVE, "malformed or out-of-order reply from the candidate process")
        if "raise" in reply:
            raise rebuild_exception(reply["raise"])
        if "unverifiable" in reply:
            raise self.stop(EXIT_UNVERIFIABLE, f"candidate returned a value the oracle cannot verify outside the "
                                               f"candidate process: {str(reply['unverifiable'])[:200]}")
        if not isinstance(reply.get("ok"), dict):
            raise self.stop(EXIT_INCONCLUSIVE, "malformed reply from the candidate process")
        return reply["ok"]

    def value(self, data: object) -> object:
        try:
            return decode(data)
        except (ProtocolViolation, RecursionError, MemoryError) as e:
            raise self.stop(EXIT_INCONCLUSIVE, f"malformed value from the candidate process: {e}") from None


def _install_proxies(channel: Channel, worktree: str) -> None:
    import importlib
    import importlib.abc
    import importlib.machinery
    import types

    roots: dict[str, bool] = {}

    def candidate_root(name: str) -> bool:
        """A top-level module or package found in the worktree (located on disk, never executed here)."""
        top = name.partition(".")[0]
        if top not in roots:
            roots[top] = importlib.machinery.PathFinder.find_spec(top, [worktree]) is not None
        return roots[top]

    class ProxyCallable:
        def __init__(self, module: str, attr: str):
            self._module, self._attr = module, attr

        def __repr__(self) -> str:
            return f"<candidate callable {self._module}.{self._attr}>"

        def __call__(self, *args, **kwargs):
            try:
                payload = {"op": "call", "module": self._module, "attr": self._attr,
                           "args": [encode(a) for a in args], "kwargs": [[k, encode(v)] for k, v in kwargs.items()]}
            except Unencodable as e:
                raise channel.stop(EXIT_INCONCLUSIVE, f"the oracle passed a value this driver cannot send to the "
                                                      f"candidate: {e}") from None
            return channel.value(channel.request(payload).get("value"))

    class Opaque:
        """A candidate value with no plain-data form. Any use that could decide an assertion is unverifiable."""

        def __init__(self, module: str, attr: str, kind: str):
            self.description = f"<candidate {kind} {module}.{attr}>"

        def __repr__(self) -> str:
            return self.description

        def _refuse(self, *_args):
            raise channel.stop(EXIT_UNVERIFIABLE, f"the oracle used {self.description}, which has no plain-data form")

        __bool__ = __eq__ = __ne__ = __lt__ = __le__ = __gt__ = __ge__ = __contains__ = __len__ = _refuse
        __hash__ = object.__hash__

    class ProxyModule(types.ModuleType):
        def __getattr__(self, attr: str):
            if attr.startswith("__") and attr.endswith("__"):
                raise AttributeError(attr)
            reply = channel.request({"op": "get", "module": self.__name__, "attr": attr})
            kind = reply.get("kind")
            if kind == "value":
                return channel.value(reply.get("value"))
            if kind == "callable":
                return ProxyCallable(self.__name__, attr)
            name = reply.get("name")
            if kind == "module" and isinstance(name, str) and (candidate_root(name) or name in sys.modules):
                return importlib.import_module(name)  # a candidate module (proxied) or one already loaded here
            return Opaque(self.__name__, attr, str(reply.get("type", "object"))[:100])

    class Loader(importlib.abc.Loader):
        def create_module(self, spec):
            reply = channel.request({"op": "import", "module": spec.name})
            module = ProxyModule(spec.name)
            if reply.get("package"):
                module.__path__ = []
            names = reply.get("all")
            if isinstance(names, list) and all(isinstance(n, str) for n in names):
                module.__all__ = names  # type: ignore[attr-defined]
            return module

        def exec_module(self, module) -> None:
            return None

    class Finder(importlib.abc.MetaPathFinder):
        """Last on the meta path: only worktree modules the trusted interpreter cannot import itself are proxied."""

        def find_spec(self, fullname, path, target=None):
            if not candidate_root(fullname):
                return None
            return importlib.machinery.ModuleSpec(fullname, Loader(), is_package=True)

    sys.meta_path.append(Finder())


def _clean_path() -> None:
    """Defence in depth behind -I: no relative entry and nothing at or below the working directory."""
    try:
        import posix as native
    except ImportError:
        import nt as native  # type: ignore[no-redef]

    def norm(p: str) -> str:
        p = p.replace("\\", "/").rstrip("/")
        return p.lower() if sys.platform == "win32" else p

    cwd = norm(native.getcwd())  # type: ignore[attr-defined, unused-ignore]  # needed on Windows only
    sys.path[:] = [p for p in sys.path if (p.startswith("/") or p[1:3] in (":/", ":\\"))
                   and norm(p) != cwd and not norm(p).startswith(cwd + "/")]


def _non_dumpable() -> None:
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 4
    except (OSError, AttributeError):
        print("SF-ORACLE: warning: could not mark the driver non-dumpable", flush=True)


class Partner:
    """The candidate process when the host started it, under another identity: only its two pipes are known here.
    A process that can start nothing under another identity could not keep the oracle from its own child."""

    def __init__(self, handle: int):
        import msvcrt
        import os
        self.stdin = os.fdopen(msvcrt.open_osfhandle(handle, 0), "wb")  # type: ignore[attr-defined, unused-ignore]
        self.stdout = os.fdopen(os.dup(0), "rb")

    def poll(self) -> None:
        return None

    def wait(self, timeout: float) -> None:
        return None

    def kill(self) -> None:
        return None  # the host ends it together with this process


def main(oracle: str, channel_handle: str | None = None) -> int:
    _clean_path()
    import json  # noqa: F401  loaded before the proxies exist, like everything the driver itself needs
    import os
    import subprocess
    import traceback
    _non_dumpable()
    worktree = os.getcwd()
    child = Partner(int(channel_handle)) if channel_handle else subprocess.Popen([sys.executable, os.path.abspath(__file__), "--child"], cwd=worktree,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    channel = Channel(child)
    _install_proxies(channel, worktree)
    code = EXIT_PASSED
    try:
        exec(compile(oracle, "<oracle>", "exec"), {"__name__": "__oracle__"})  # noqa: S102  trusted oracle source
    except DriverStop:
        pass  # recorded on the channel
    except Exception:  # noqa: BLE001  any oracle failure is a specification violation
        traceback.print_exc(limit=8, file=sys.stdout)
        code = EXIT_VIOLATED
    finally:
        try:
            if child.stdin is not None:
                child.stdin.close()
            child.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            child.kill()
    if channel.failure is not None:  # even if the oracle swallowed it, a broken channel is never a pass
        print(f"SF-ORACLE: {channel.failure.reason}", flush=True)
        return channel.failure.code
    print("SF-ORACLE: " + ("specification violated" if code else "complete"), flush=True)
    return code


# ---- child (candidate) side ----------------------------------------------------------------------------------------
def _describe(value: object) -> dict:
    import types
    if isinstance(value, types.ModuleType):
        return {"kind": "module", "name": value.__name__}
    if callable(value):
        return {"kind": "callable"}
    try:
        return {"kind": "value", "value": encode(value)}
    except Unencodable:
        return {"kind": "opaque", "type": type(value).__name__}


def _handle(request: dict) -> dict:
    import importlib
    op, module_name = request.get("op"), request.get("module")
    try:
        module = importlib.import_module(str(module_name))
        if op == "import":
            names = getattr(module, "__all__", None)
            names = list(names) if isinstance(names, (list, tuple)) else [n for n in vars(module) if
                                                                          not n.startswith("_")]
            return {"ok": {"package": hasattr(module, "__path__"), "all": [str(n) for n in names]}}
        target = getattr(module, str(request.get("attr")))
        if op == "get":
            return {"ok": _describe(target)}
        if op == "call":
            args = [decode(a) for a in request.get("args", [])]
            kwargs = {str(k): decode(v) for k, v in request.get("kwargs", [])}
            result = target(*args, **kwargs)
            try:
                return {"ok": {"value": encode(result)}}
            except Unencodable as e:
                return {"unverifiable": str(e)}
        return {"raise": {"mro": ["ValueError"], "message": f"unknown operation {op!r}"}}
    except Exception as e:  # noqa: BLE001  reported to the oracle as the candidate's exception
        try:
            message = str(e)
        except Exception:  # noqa: BLE001
            message = "<unprintable>"
        return {"raise": {"mro": [c.__name__ for c in type(e).__mro__], "message": message[:MAX_MESSAGE]}}


def child_main() -> int:
    import json
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [os.getcwd()] + [p for p in sys.path if p and os.path.abspath(p) != here]
    requests, replies = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")
    devnull = os.open(os.devnull, os.O_RDONLY)
    os.dup2(devnull, 0)
    os.dup2(2, 1)  # candidate output goes to stderr, never onto the reply channel
    for line in requests:
        request = json.loads(line)
        reply = {**_handle(request), "id": request.get("id")}
        replies.write(json.dumps(reply).encode("utf-8") + b"\n")
        replies.flush()
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        sys.exit(child_main())
    import os as _os
    _oracle = _os.environ.pop(ORACLE_ENV, None)  # gone before the candidate process inherits the environment
    _channel = _os.environ.pop("SF_CHANNEL", None)
    if len(sys.argv) != 1 or _oracle is None:
        sys.exit(EXIT_INCONCLUSIVE)
    sys.exit(main(_oracle, _channel))
