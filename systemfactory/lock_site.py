"""Becomes `sitecustomize.py` of the small Python inside the protection built into Windows (see `appcontainer`).

Some versions of Windows keep locked-in programs from the device `nul`. pytest and `subprocess.DEVNULL` need it, so
there `os.devnull` becomes a file in the program's own temporary folder. Unlike the device it keeps what is written.

Since 3.12.4, Python gives a folder made with mode 0o700 to its owner alone on Windows. A locked-in program is not
the owner, so it could not use its own temporary folders. They already lie in a folder that only it may use."""
import os

_mkdir = os.mkdir


def mkdir(path, mode=0o777, *, dir_fd=None):
    return _mkdir(path, 0o777 if mode == 0o700 else mode, dir_fd=dir_fd)


os.mkdir = mkdir


def null_device():
    try:
        os.close(os.open(os.devnull, os.O_RDWR))
    except PermissionError:
        path = os.path.join(os.environ["TEMP"], "nul.txt")
        os.close(os.open(path, os.O_RDWR | os.O_CREAT))
        return path
    return os.devnull


os.devnull = null_device()
