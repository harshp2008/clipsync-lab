"""The incoming feed with separate daemon processes: ``scripts/incoming_feed_live_check.py``.

Runs its quick cases (one image, two senders at once, clipsync restarting mid-transfer, about
15 s) as a gate. The slow ones (``failed`` waits out the write retries, ``timeout`` the feed's
deadline: about 85 s together) and ``three`` and ``big`` are run by hand:
``python3 scripts/incoming_feed_live_check.py``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_the_quick_live_cases_pass_with_separate_processes(tmp_path: Path) -> None:
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "incoming_feed_live_check.py"),
         "--workdir", str(tmp_path / "live"),
         "--case", "one", "--case", "two", "--case", "restart"],
        cwd=REPO, capture_output=True, text=True, timeout=240,
    )
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
    assert "PASS: 3 of 3 cases" in done.stdout
