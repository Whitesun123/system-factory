"""Exclusive OS locks on an open file. Separate opens of one file exclude each other, within a process and between
processes, and the operating system releases the lock when its holder dies. `acquire` raises OSError when held."""
from __future__ import annotations

import sys
from typing import IO

if sys.platform == "win32":
    import msvcrt

    def acquire(f: IO[bytes]) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

    def release(f: IO[bytes]) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def acquire(f: IO[bytes]) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def release(f: IO[bytes]) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
