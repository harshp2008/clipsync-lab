"""B76: ``--once`` polled before the hub had said what the group holds.

The B68 rule keeps what was on the clipboard at the start until the hub has answered.
``--once`` polls one time and exits, so a slow answer meant the clip was never sent,
with exit code 0.
"""

from __future__ import annotations

import json
from pathlib import Path
import time

from clipsync.clipboard import FakeClipboard
from clipsync.daemon import main
from clipsync.protocol import text_payload


class SlowHub:
    """A transport whose hub answers "does the group hold a clip?" only after a while."""

    def __init__(self, answer: bool | None, after: float) -> None:
        self.answer, self.after = answer, after
        self.connected = False
        self.sent: list[bytes] = []
        self._since = 0.0

    def connect(self) -> None:
        self.connected, self._since = True, time.monotonic()

    def close(self) -> None:
        self.connected = False

    def group_has_clip(self) -> bool | None:
        return self.answer if time.monotonic() - self._since >= self.after else None

    def send(self, frame: bytes) -> None:
        self.sent.append(bytes(frame))

    def recv(self) -> list[bytes]:
        return []


def once(tmp_path: Path, hub: SlowHub, capsys) -> dict:
    path = tmp_path / "once.toml"
    path.write_text(
        'device_id = "laptop"\ntoken = "t"\nwill_hub = false\nconnect_timeout = 1.0\n'
        f'state_dir = "{tmp_path / "state"}"\nrelay = {{address = "127.0.0.1:9"}}\n',
        encoding="utf-8",
    )
    rc = main(
        ["--config", str(path), "--once"],
        clipboard_factory=lambda _cfg: FakeClipboard(payload=text_payload("once")),
        transport_factory=lambda _cfg: hub,
    )
    assert rc == 0
    return json.loads(capsys.readouterr().out)


def test_once_waits_for_the_hubs_answer_and_sends(tmp_path: Path, capsys) -> None:
    hub = SlowHub(answer=False, after=0.3)
    assert once(tmp_path, hub, capsys)["sent"] == 1
    assert len(hub.sent) == 1


def test_once_still_leaves_a_group_that_has_a_clip_alone(tmp_path: Path, capsys) -> None:
    """B68 holds: what was here before the start does not replace the group's clip."""
    hub = SlowHub(answer=True, after=0.3)
    assert once(tmp_path, hub, capsys)["sent"] == 0
    assert hub.sent == []


def test_once_gives_up_after_the_connect_timeout(tmp_path: Path, capsys) -> None:
    started = time.monotonic()
    assert once(tmp_path, SlowHub(answer=None, after=3600.0), capsys)["sent"] == 0
    assert 0.9 <= time.monotonic() - started < 4.0
