"""The single-relay mode off this machine needs a key (docs/security.md)."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from clipsync.config import check_relay_url_encryption, load_config
from clipsync.daemon import main as daemon_main
from clipsync.peer import main as peer_main

TOKEN = "claims-token-7f3a9c1e5b2d8f4a6c0e"


def write_relay_url_config(tmp_path: Path, url: str, extra: str = "") -> Path:
    path = tmp_path / "config.toml"
    path.write_text(
        f'device_id = "laptop"\nrelay_url = "{url}"\ntoken = "{TOKEN}"\n'
        f'clipboard_backend = "file"\nclipboard_file = "{tmp_path / "clip"}"\n{extra}',
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize("url", ["ws://192.0.2.7:48765/", "wss://hub.example.test/"])
def test_relay_url_off_this_machine_needs_a_key(tmp_path: Path, capsys, url: str) -> None:
    path = write_relay_url_config(tmp_path, url)

    assert daemon_main(["--config", str(path), "--once"]) == 2
    assert "e2e_key" in capsys.readouterr().err
    assert peer_main(["--config", str(path), "send-text", "hello"]) == 2
    assert "e2e_key" in capsys.readouterr().err


@pytest.mark.parametrize("url", ["ws://127.0.0.1:1/", "ws://localhost:1/", "ws://[::1]:1/"])
def test_relay_url_on_this_machine_needs_no_key(tmp_path: Path, url: str) -> None:
    assert check_relay_url_encryption(load_config(write_relay_url_config(tmp_path, url))) is None


def test_relay_url_with_a_key_or_allow_insecure_is_accepted(tmp_path: Path) -> None:
    url = "ws://192.0.2.7:48765/"
    keyed = write_relay_url_config(tmp_path, url, f'e2e_key = "{Fernet.generate_key().decode()}"\n')
    assert check_relay_url_encryption(load_config(keyed)) is None

    insecure = write_relay_url_config(tmp_path, url, "allow_insecure = true\n")
    assert "allow_insecure" in (check_relay_url_encryption(load_config(insecure)) or "")
