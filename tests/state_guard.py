"""Record writes made by *this process* under a watched directory (B41).

A snapshot of the real state directory cannot tell who changed it, and a running daemon
rewrites it every minute. A CPython audit hook sees only this process's own file
operations. Audit hooks cannot be removed, so ``close()`` just deactivates a guard.
Child processes are not seen; they inherit the redirected HOME / XDG_* instead.
"""

from __future__ import annotations

import os
import sys

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
_PATH_EVENTS = {
    "os.mkdir", "os.rmdir", "os.remove", "os.rename", "os.symlink", "os.link",
    "os.truncate", "os.chmod", "os.utime", "shutil.rmtree",
}
_guards: list[WriteGuard] = []
_installed = False


def _hook(event: str, args: tuple) -> None:
    if event == "open":
        path, _mode, flags = args
        if not (isinstance(flags, int) and flags & _WRITE_FLAGS):
            return
        paths = (path,)
    elif event in _PATH_EVENTS:
        paths = args[:2]
    else:
        return
    for path in paths:
        if not isinstance(path, (str, bytes, os.PathLike)):
            continue
        real = os.path.realpath(os.fsdecode(path))
        for guard in _guards:
            if real == guard.root or real.startswith(guard.root + os.sep):
                guard.writes.append(f"{event} {real}")


class WriteGuard:
    def __init__(self, root: os.PathLike | str) -> None:
        global _installed
        self.root = os.path.realpath(root)
        self.writes: list[str] = []
        _guards.append(self)
        if not _installed:
            sys.addaudithook(_hook)
            _installed = True

    def close(self) -> None:
        if self in _guards:
            _guards.remove(self)
