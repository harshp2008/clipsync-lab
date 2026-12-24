"""scripts/install.sh: --dry-run changes nothing, a second run changes nothing, the command works."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "install.sh"


def run(home: Path, *args: str, timeout: float = 240) -> subprocess.CompletedProcess:
    env = {
        "HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
        "XDG_RUNTIME_DIR": str(home / "run"),
    }
    return subprocess.run(["bash", str(SCRIPT), "--no-apt", *args], env=env,
                          capture_output=True, text=True, timeout=timeout)


def files_under(path: Path) -> list[Path]:
    return sorted(p for p in path.rglob("*") if p.name != "run")


def test_dry_run_changes_nothing(tmp_path):
    (tmp_path / "run").mkdir()
    before = files_under(tmp_path)
    done = run(tmp_path, "--dry-run")
    assert done.returncode == 0, done.stdout + done.stderr
    assert files_under(tmp_path) == before
    assert "would run:" in done.stdout


@pytest.mark.skipif(
    subprocess.run(["/usr/bin/python3", "-c", "import ensurepip, cryptography, websockets"],
                   capture_output=True).returncode != 0,
    reason="needs python3-venv, python3-cryptography and python3-websockets",
)
def test_install_twice_then_the_command_works(tmp_path):
    (tmp_path / "run").mkdir()
    first = run(tmp_path, "--no-join")
    assert first.returncode == 0, first.stdout + first.stderr
    wrapper = tmp_path / ".local" / "bin" / "clipsync"
    assert os.access(wrapper, os.X_OK)
    second = run(tmp_path, "--no-join")
    assert second.returncode == 0
    assert "venv: " in second.stdout and "is there" in second.stdout
    assert "command: " in second.stdout and "wrote" not in second.stdout
    doctor = subprocess.run([str(wrapper), "doctor", "--json"], capture_output=True, text=True,
                            env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin",
                                 "XDG_RUNTIME_DIR": str(tmp_path / "run")}, timeout=60)
    assert doctor.returncode == 1
    report = json.loads(doctor.stdout)
    assert report["ok"] is False and "no config" in report["problems"][0]["problem"]


def test_a_foreign_command_is_left_alone(tmp_path):
    (tmp_path / "run").mkdir()
    wrapper = tmp_path / ".local" / "bin" / "clipsync"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text("#!/bin/sh\necho mine\n")
    done = run(tmp_path, "--dry-run")
    assert "leaving it" in done.stdout
    assert wrapper.read_text() == "#!/bin/sh\necho mine\n"
