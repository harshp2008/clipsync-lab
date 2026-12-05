"""Shared pytest setup for the clipsync-lab suite (test-side only).

Two session-scoped autouse fixtures keep the suite hermetic and quiet:

``_quiet_websockets_logger`` raises the third-party ``websockets`` logger to WARNING
while tests run.  The library logs one INFO line per connect/close; those records can
hit pytest's capture stream just as it is being suspended at the end of a test, which
produces the noisy ``--- Logging error --- ... I/O operation on closed file``
traceback.  This changes no production logging and no test-level assertion.

``_hermetic_xdg_state`` points ``HOME`` and the XDG base directories at a fresh
temporary directory for the whole session.  Production code resolves its default
state directory as ``$XDG_STATE_HOME/meshcore`` (or ``~/.local/state/meshcore``), so
without this redirect every test that builds a ``MeshConfig`` without an explicit
``state_dir`` writes ``last_good.json`` into the developer's real home.  At the end of
the session the fixture compares a stat-only snapshot of the *real* state directory
and fails the session if anything was created, removed, or changed.  File contents
are never read.
"""

from __future__ import annotations

import faulthandler
import json
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# Captured at import time, before the fixture rewrites HOME / XDG_*.
_REAL_HOME = Path(os.path.expanduser("~"))
_REAL_XDG_STATE_HOME = os.environ.get("XDG_STATE_HOME", "").strip()


def _real_state_dir() -> Path:
    """The state directory production code would use right now."""
    if _REAL_XDG_STATE_HOME:
        return Path(_REAL_XDG_STATE_HOME).expanduser() / "meshcore"
    return _REAL_HOME / ".local" / "state" / "meshcore"


def _state_snapshot(root: Path) -> dict[str, object]:
    """Return a stat-only snapshot of ``root`` (names, mtimes, sizes; no contents)."""
    if not root.exists():
        return {"exists": False, "entries": {}}
    entries: dict[str, list[int]] = {}
    for path in [root, *root.rglob("*")]:
        try:
            stat = path.stat()
        except OSError:
            continue
        rel = "." if path == root else str(path.relative_to(root))
        entries[rel] = [stat.st_mtime_ns, stat.st_size, stat.st_mode]
    return {"exists": True, "entries": entries}


def _describe_change(before: dict, after: dict) -> str:
    before_entries = before.get("entries", {})
    after_entries = after.get("entries", {})
    added = sorted(set(after_entries) - set(before_entries))
    removed = sorted(set(before_entries) - set(after_entries))
    changed = sorted(
        name
        for name in set(before_entries) & set(after_entries)
        if before_entries[name] != after_entries[name]
    )
    return (
        "the real state directory changed during the test session: "
        f"added={added}, removed={removed}, modified={changed}"
    )


@pytest.fixture(scope="session", autouse=True)
def _quiet_websockets_logger():
    logger = logging.getLogger("websockets")
    previous_level = logger.level
    logger.setLevel(logging.WARNING)
    try:
        yield
    finally:
        logger.setLevel(previous_level)


@pytest.fixture(scope="session", autouse=True)
def _hermetic_xdg_state():
    """Redirect HOME and XDG_* to a temp dir; fail if the real state dir changes."""
    real_state_dir = _real_state_dir()
    before = _state_snapshot(real_state_dir)

    root = Path(tempfile.mkdtemp(prefix="clipsync-hermetic-"))
    home = root / "home"
    state = root / "state"
    config = root / "config"
    data = root / "data"
    cache = root / "cache"
    runtime = root / "run"  # the daemon's control socket goes here
    for directory in (home, state, config, data, cache, runtime):
        directory.mkdir(parents=True, exist_ok=True)

    hermetic_env = {
        "HOME": str(home),
        "XDG_STATE_HOME": str(state),
        "XDG_CONFIG_HOME": str(config),
        "XDG_DATA_HOME": str(data),
        "XDG_CACHE_HOME": str(cache),
        "XDG_RUNTIME_DIR": str(runtime),
        # Empty means "use the default": never a real daemon's socket.
        "CLIPSYNC_CONTROL_SOCKET": "",
    }
    baseline_file = root / "real-state-baseline.json"
    baseline_file.write_text(json.dumps(before), encoding="utf-8")

    saved = {key: os.environ.get(key) for key in hermetic_env}
    previous_baseline = os.environ.get("CLIPSYNC_REAL_STATE_BASELINE")
    previous_root = os.environ.get("CLIPSYNC_HERMETIC_ROOT")
    os.environ.update(hermetic_env)
    os.environ["CLIPSYNC_REAL_STATE_BASELINE"] = str(baseline_file)
    os.environ["CLIPSYNC_HERMETIC_ROOT"] = str(root)

    try:
        yield root
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if previous_baseline is None:
            os.environ.pop("CLIPSYNC_REAL_STATE_BASELINE", None)
        else:
            os.environ["CLIPSYNC_REAL_STATE_BASELINE"] = previous_baseline
        if previous_root is None:
            os.environ.pop("CLIPSYNC_HERMETIC_ROOT", None)
        else:
            os.environ["CLIPSYNC_HERMETIC_ROOT"] = previous_root
        shutil.rmtree(root, ignore_errors=True)
        after = _state_snapshot(real_state_dir)
        if after != before:
            pytest.fail(
                _describe_change(before, after) + f" ({real_state_dir})",
                pytrace=False,
            )


# -- per-test hang guard ------------------------------------------------------
#
# A deadlocked test used to block the whole run with no output. The process now
# always has a deadline (per test, and around collection and exit): when it
# passes, every thread's stack is dumped and the process exits non-zero. Stdlib
# only (pytest-timeout is not installed on the target machines). Do not combine
# with pytest's ``faulthandler_timeout``: both use the same timer.
#
# ``CLIPSYNC_TEST_TIMEOUT``    seconds per test (0 disables)
# ``CLIPSYNC_HANG_DUMP_DIR``   write the dump to a file there instead of stderr
#                              (a nested pytest run's stderr is a pipe)

_TEST_TIMEOUT_S = float(os.environ.get("CLIPSYNC_TEST_TIMEOUT", "90"))
# These run a whole suite or the end-to-end smoke script in a subprocess.
_SLOW_TESTS = {"test_g7_clean_shell_has_no_logging_noise": 360.0}
_dump_file = None
_deadline_s = _TEST_TIMEOUT_S


def _arm(seconds: float) -> None:
    """(Re)start the single process-wide dump-and-exit timer."""
    if _TEST_TIMEOUT_S > 0 and _dump_file is not None:
        faulthandler.dump_traceback_later(seconds, exit=True, file=_dump_file)


def pytest_configure(config):
    global _dump_file
    dump_dir = os.environ.get("CLIPSYNC_HANG_DUMP_DIR")
    if dump_dir:
        _dump_file = open(Path(dump_dir) / f"hang-{os.getpid()}.txt", "w")
    else:
        # Capture is suspended here, so this is the real stderr.
        _dump_file = os.fdopen(os.dup(sys.stderr.fileno()), "w")
    _arm(_TEST_TIMEOUT_S)  # collection


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    global _deadline_s
    _deadline_s = _SLOW_TESTS.get(item.name, _TEST_TIMEOUT_S)
    _arm(_deadline_s)
    try:
        yield
    finally:
        _deadline_s = _TEST_TIMEOUT_S
        _arm(_deadline_s)  # between tests and session teardown


@pytest.hookimpl(trylast=True)
def pytest_exception_interact(node, call, report):
    # pytest's own faulthandler plugin cancels the timer here (on every failure).
    _arm(_deadline_s)


def pytest_unconfigure(config):
    _arm(_TEST_TIMEOUT_S)  # interpreter shutdown can hang too
