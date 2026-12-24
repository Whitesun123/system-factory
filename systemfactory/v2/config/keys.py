"""API keys that a person saved from the dashboard. They live in the operating system's own credential store, encrypted
for the signed-in user, and never in a file, a configuration, a database, a log or an answer of the API.

Only Windows is supported. Elsewhere a key comes from an environment variable that the configuration file names."""
from __future__ import annotations

import ctypes
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Protocol

MAX_KEY_CHARS = 512
MIN_KEY_CHARS = 8
SERVICE = "SystemFactory"
GENERIC, LOCAL_MACHINE, NOT_FOUND = 1, 2, 1168


class KeyStoreError(ValueError):
    """The key could not be saved, read or removed. The message never contains it."""


class KeyStore(Protocol):
    @property
    def unavailable(self) -> str | None:
        """Why keys cannot be saved here, or None."""
        ...

    def read(self, vendor: str) -> str | None: ...

    def write(self, vendor: str, key: str) -> None: ...

    def delete(self, vendor: str) -> None: ...


def usable(key: str) -> str:
    """The key as it goes into a header, or KeyStoreError. Spaces around a pasted key are not part of it."""
    key = key.strip()
    if not MIN_KEY_CHARS <= len(key) <= MAX_KEY_CHARS or not key.isascii() or not key.isprintable() or " " in key:
        raise KeyStoreError("This does not look like an API key: use the key alone, without spaces or line breaks.")
    return key


class NoKeyStore:
    unavailable = ("Keys can be saved from this page on Windows only. Here, put the key into an environment variable and "
                   "name that variable as credential_env in the configuration file.")

    def read(self, vendor: str) -> str | None:
        return None

    def write(self, vendor: str, key: str) -> None:
        raise KeyStoreError(self.unavailable)

    def delete(self, vendor: str) -> None:
        raise KeyStoreError(self.unavailable)


class MemoryKeyStore:
    """For tests: nothing outlives the process."""
    unavailable: str | None = None

    def __init__(self) -> None:
        self._keys: dict[str, str] = {}

    def read(self, vendor: str) -> str | None:
        return self._keys.get(vendor)

    def write(self, vendor: str, key: str) -> None:
        self._keys[vendor] = usable(key)

    def delete(self, vendor: str) -> None:
        self._keys.pop(vendor, None)


if sys.platform == "win32":
    from ctypes import wintypes

    class _Credential(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    def _library() -> Any:
        lib = ctypes.WinDLL("advapi32", use_last_error=True)
        lib.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
        lib.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.POINTER(ctypes.POINTER(_Credential))]
        lib.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        lib.CredFree.argtypes, lib.CredFree.restype = [ctypes.c_void_p], None
        return lib

    class WindowsKeyStore:
        """Windows Credential Manager, for the signed-in user on this computer. The entries can be seen and removed there."""
        unavailable: str | None = None

        def __init__(self, service: str = SERVICE):
            self._service, self._lib = service, _library()

        def _name(self, vendor: str) -> str:
            return f"{self._service}:{vendor}"

        def read(self, vendor: str) -> str | None:
            found = ctypes.POINTER(_Credential)()
            if not self._lib.CredReadW(self._name(vendor), GENERIC, 0, ctypes.byref(found)):
                return None if self._missing() else self._fail("read")
            try:
                entry = found.contents
                return usable(ctypes.string_at(entry.CredentialBlob, entry.CredentialBlobSize).decode("ascii"))
            except (UnicodeDecodeError, KeyStoreError) as e:
                raise KeyStoreError("The saved key cannot be read. Save it again on the Configuration page.") from e
            finally:
                self._lib.CredFree(found)

        def write(self, vendor: str, key: str) -> None:
            raw = usable(key).encode("ascii")
            blob = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
            entry = _Credential(Type=GENERIC, TargetName=self._name(vendor), CredentialBlobSize=len(raw),
                                CredentialBlob=ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte)), Persist=LOCAL_MACHINE,
                                UserName=vendor)
            if not self._lib.CredWriteW(ctypes.byref(entry), 0):
                self._fail("saved")

        def delete(self, vendor: str) -> None:
            if not self._lib.CredDeleteW(self._name(vendor), GENERIC, 0) and not self._missing():
                self._fail("removed")

        @staticmethod
        def _missing() -> bool:
            return ctypes.get_last_error() == NOT_FOUND

        @staticmethod
        def _fail(what: str) -> None:
            raise KeyStoreError(f"The key could not be {what}: Windows Credential Manager reported error "
                                f"{ctypes.get_last_error()}.")


def _default() -> KeyStore:
    if sys.platform == "win32":
        return WindowsKeyStore()
    return NoKeyStore()


_store: KeyStore | None = None


def current() -> KeyStore:
    global _store
    if _store is None:
        _store = _default()
    return _store


@contextmanager
def using(store: KeyStore) -> Iterator[KeyStore]:
    """Another store for the length of a block: tests never see or change the keys of the person who runs them."""
    global _store
    before, _store = _store, store
    try:
        yield store
    finally:
        _store = before
