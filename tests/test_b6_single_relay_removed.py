"""B6 / P7: clipsync's single-relay mode is gone; meshcore is the only path."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import threading

import pytest

from clipsync.clipboard import FakeClipboard
from clipsync.config import ConfigError, load_config
from clipsync.daemon import build_transport, main

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE = 'device_id = "lap"\ntoken = "tok"\n'


def config_file(tmp_path: Path, extra: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(BASE + extra, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "extra",
    [
        'relay_url = "ws://127.0.0.1:9/"\n',
        # Beside a mesh table too: a key that does nothing must not pass silently.
        'relay_url = "ws://127.0.0.1:9/"\nrelay = {address = "127.0.0.1:9"}\n',
    ],
)
def test_relay_url_is_refused_with_what_to_use_instead(tmp_path: Path, extra: str) -> None:
    with pytest.raises(ConfigError) as caught:
        load_config(config_file(tmp_path, extra))
    message = str(caught.value)
    assert "relay_url" in message and "[relay]" in message and "[[peers]]" in message


def test_a_config_with_no_way_to_reach_anyone_says_so(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as caught:
        load_config(config_file(tmp_path, ""))
    assert "[relay]" in str(caught.value) and "[[peers]]" in str(caught.value)


def test_a_bad_group_key_is_still_refused(tmp_path: Path) -> None:
    extra = 'relay = {address = "127.0.0.1:9"}\ne2e_key = "not-a-fernet-key"\n'
    with pytest.raises(ConfigError) as caught:
        load_config(config_file(tmp_path, extra))
    assert "e2e_key" in str(caught.value)
    assert "not-a-fernet-key" not in str(caught.value)


@pytest.mark.parametrize("once", [["--once"], []])
def test_a_remote_hub_without_a_group_key_is_one_line_not_a_traceback(
    tmp_path: Path, capsys, once: list[str]
) -> None:
    """Single-relay mode allowed this; a mesh node does not, and must say so."""
    path = config_file(
        tmp_path,
        'will_hub = false\nrelay = {address = "192.0.2.1:48765"}\n'
        f'state_dir = "{tmp_path / "state"}"\n',
    )
    stop = threading.Event()
    timer = threading.Timer(5.0, stop.set)  # only reached if it wrongly keeps running
    timer.start()
    try:
        rc = main(
            ["--config", str(path), *once],
            clipboard_factory=lambda _cfg: FakeClipboard(),
            stop_event=stop,
        )
    finally:
        timer.cancel()
    assert rc == 2
    err = capsys.readouterr().err
    assert "e2e_key" in err and "Traceback" not in err


def test_the_default_transport_is_a_mesh_node(tmp_path: Path) -> None:
    from clipsync.state_transport import MeshStateTransport

    path = config_file(tmp_path, 'relay = {address = "127.0.0.1:9"}\n')
    transport = build_transport(load_config(path))
    try:
        assert isinstance(transport, MeshStateTransport)
    finally:
        transport.close()


@pytest.mark.parametrize(
    "module",
    [
        "clipsync.crypto",
        "clipsync.mesh_transport",
        "clipsync.peer",
        "clipsync.relay_cli",
        "clipsync.relay_server",
        "clipsync.relay_transport",
    ],
)
def test_the_single_relay_modules_are_gone(module: str) -> None:
    assert importlib.util.find_spec(module) is None


def test_no_console_script_points_at_the_single_relay_path() -> None:
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "clipsync.relay_cli" not in text and "clipsync.peer" not in text
