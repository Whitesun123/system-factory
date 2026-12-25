"""Becomes `sitecustomize.py` of the small Python inside the protection built into Windows (see `appcontainer`).

Since 3.12.4, Python gives a folder made with mode 0o700 to its owner alone on Windows. A locked-in program is not
the owner, so it could not use its own temporary folders. They already lie in a folder that only it may use."""
import os

_mkdir = os.mkdir


def mkdir(path, mode=0o777, *, dir_fd=None):
    return _mkdir(path, 0o777 if mode == 0o700 else mode, dir_fd=dir_fd)


os.mkdir = mkdir
