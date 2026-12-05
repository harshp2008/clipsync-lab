"""Wait for a child process to report that it is ready (replaces fixed sleeps)."""

from __future__ import annotations

import os
import select
import subprocess
import time


def wait_for_stderr(proc: subprocess.Popen, needle: str, timeout: float = 60.0) -> str:
    """Block until ``needle`` appears on ``proc.stderr``; return what was read.

    Reads the file descriptor directly, so call it before any buffered read; a
    later ``communicate()`` returns the rest.
    """
    fd = proc.stderr.fileno()
    seen = b""
    deadline = time.monotonic() + timeout
    while needle.encode() not in seen:
        remaining = deadline - time.monotonic()
        assert remaining > 0, f"no {needle!r} within {timeout:.0f} s: {seen!r}"
        if select.select([fd], [], [], remaining)[0]:
            chunk = os.read(fd, 4096)
            assert chunk, f"process closed stderr before {needle!r}: {seen!r}"
            seen += chunk
    return seen.decode(errors="replace")
