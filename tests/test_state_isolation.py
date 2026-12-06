"""Hermetic state isolation: no test or script may write into the real home.

Guards two regressions that produced ``~/.local/state/meshcore/last_good.json`` on a
developer machine: (a) a node built from a config without ``state_dir`` falling back
to the real XDG state dir, and (b) helper scripts spawning daemons that inherit the
caller's HOME.  See ``tests/conftest.py`` for the session-wide redirect.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests.state_guard import WriteGuard

REPO_ROOT = Path(__file__).resolve().parents[1]

_POISONED_NODE_SCRIPT = r'''
"""Start/stop a node with writes outside the allowed temp dir made fatal."""
import os
import sys
from pathlib import Path

allowed = Path(os.environ["POISON_ALLOWED"]).resolve()


def _under(path: object) -> bool:
    try:
        Path(os.fsdecode(path)).resolve().relative_to(allowed)
        return True
    except (ValueError, OSError, TypeError):
        return False


def _block(path: object) -> None:
    sys.stderr.write(f"POISON-WRITE {path!r}\n")
    sys.stderr.flush()
    os._exit(3)


def _guard(path: object) -> None:
    if isinstance(path, int):  # already-open file descriptor
        return
    if not _under(path):
        _block(path)


def _hook(event: str, args: tuple) -> None:
    if event == "open":
        path, mode, flags = args
        writing = False
        if mode:
            writing = any(ch in str(mode) for ch in "wax+")
        elif isinstance(flags, int):
            writing = bool(
                flags
                & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC)
            )
        if writing:
            _guard(path)
        return
    if event in (
        "os.mkdir",
        "os.rmdir",
        "os.remove",
        "os.rename",
        "os.replace",
        "os.symlink",
        "os.link",
        "os.truncate",
        "os.chmod",
        "os.utime",
    ):
        for arg in args[:2]:
            if isinstance(arg, (str, bytes)):
                _guard(arg)


sys.addaudithook(_hook)

from meshcore.addressing import Address, LastGoodStore, default_state_dir
from meshcore.config import MeshConfig
from meshcore.node import Node

state_dir = default_state_dir()
state_file = state_dir / "last_good.json"
LastGoodStore(state_file).set("probe", Address("static", "127.0.0.1", 9))

node = Node(
    MeshConfig(
        device_id="isolation",
        name="Isolation",
        token="isolation-token",
        port=0,
        discovery=False,
        heartbeat=0.05,
        probe_timeout=0.1,
    )
)
node.start()
node.stop()
print(f"POISON-OK {state_file}")
'''


def test_default_state_writes_cannot_escape_the_temp_dir(tmp_path: Path) -> None:
    poisoned_home = tmp_path / "poisoned-home"
    poisoned_home.mkdir()
    allowed = tmp_path / "allowed"
    allowed.mkdir()

    script = tmp_path / "poisoned_node.py"
    script.write_text(_POISONED_NODE_SCRIPT, encoding="utf-8")

    env = os.environ.copy()
    env.update(
        {
            "HOME": str(poisoned_home),
            "XDG_STATE_HOME": str(allowed / "state"),
            "XDG_CONFIG_HOME": str(allowed / "config"),
            "XDG_DATA_HOME": str(allowed / "data"),
            "XDG_CACHE_HOME": str(allowed / "cache"),
            "POISON_ALLOWED": str(allowed),
            "PYTHONPATH": str(REPO_ROOT),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
        }
    )

    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, (
        f"poisoned node wrote outside the allowed temp dir or failed:\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "POISON-WRITE" not in result.stderr, result.stderr
    assert "POISON-OK" in result.stdout, result.stdout
    assert (allowed / "state" / "meshcore" / "last_good.json").is_file()
    assert list(poisoned_home.rglob("*")) == [], "node wrote under the poisoned HOME"


def test_the_suite_has_not_written_the_real_state_dir(request) -> None:
    plugins = request.config.pluginmanager.get_plugins()
    conftest = next(p for p in plugins if hasattr(p, "REAL_STATE_GUARD"))
    assert conftest.REAL_STATE_GUARD.writes == []


def test_guard_catches_a_real_write_and_ignores_other_processes(tmp_path: Path) -> None:
    stand_in = tmp_path / "meshcore"
    stand_in.mkdir()
    guard = WriteGuard(stand_in)
    try:
        # Another process (like the live daemon) writing there is not our write.
        other = "import sys; open(sys.argv[1], 'w').close()"
        subprocess.run([sys.executable, "-c", other, str(stand_in / "theirs")], check=True)
        (stand_in / "theirs").read_bytes()
        assert guard.writes == []

        (stand_in / "deliberate.json").write_text("{}", encoding="utf-8")
        assert any("deliberate.json" in entry for entry in guard.writes)

        for change in (
            lambda: os.replace(stand_in / "deliberate.json", stand_in / "renamed.json"),
            lambda: (stand_in / "renamed.json").unlink(),
            lambda: (stand_in / "subdir").mkdir(),
        ):
            seen = len(guard.writes)
            change()
            assert len(guard.writes) > seen
    finally:
        guard.close()
