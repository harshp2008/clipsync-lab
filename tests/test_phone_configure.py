"""B32: ``scripts/phone_configure.py`` must not put the token or key on a command line.

The phone's ``adbd`` writes the command of ``adb shell <command>`` to the system log, so
the secrets go over standard input.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "phone_configure.py"
TOKEN = "b32-test-token-b32-test-token"


def test_secrets_go_to_adb_over_stdin_only(tmp_path: Path):
    key = Fernet.generate_key().decode("ascii")
    config = tmp_path / "member.toml"
    config.write_text(
        f'device_id = "laptop"\ngroup_id = "g"\ntoken = "{TOKEN}"\ne2e_key = "{key}"\n'
        'bind = "192.0.2.1"\nport = 48765\n'
        '[[peers]]\ndevice_id = "phone"\nname = "Phone"\naddress = "127.0.0.1:9"\n'
    )
    adb = tmp_path / "adb"
    adb.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{tmp_path}/argv'\ncat > '{tmp_path}/stdin'\n"
    )
    adb.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    done = subprocess.run(
        [sys.executable, str(SCRIPT), str(config), "--serial", "ABC"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert done.returncode == 0, done.stderr
    argv = (tmp_path / "argv").read_text()
    sent = (tmp_path / "stdin").read_text()
    assert argv.split() == ["-s", "ABC", "shell"]
    for secret in (TOKEN, key):
        assert secret not in argv + done.stdout + done.stderr
        assert secret in sent
    assert sent.startswith("am start -n app.clipsync.android/.DebugConfigActivity ")
