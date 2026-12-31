"""The reference reader of the ``incoming`` feed and ``clipsync incoming`` (2026-12-31).

``clipsync/incoming_reader.py``, ``docs/design/incoming-feed-readers.md``. The rules on their
own first (tiles, order, restart), then the client against the fake feed script and against
real daemons on a real hub in this process.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
import time
from pathlib import Path


from clipsync.control import ControlServer
from clipsync.incoming_reader import RESTARTED, TileBoard, main, watch
from clipsync.protocol import image_payload
from tests.test_incoming_feed import _image, _wait_coming_ready, pair  # noqa: F401 - fixture

REPO = Path(__file__).resolve().parents[1]


def _entry(key_ms: int, state: str, *, author: str = "tablet-1", counter: int = 0, **extra) -> dict:
    out = {
        "event": "incoming",
        "v": 1,
        "session": "s1",
        "id": f"{key_ms}.{counter}.{author}",
        "from": {"id": author, "name": author.split("-")[0].title(), "kind": None, "color": None},
        "order": [key_ms, counter],
        "kind": "image",
        "mime": "image/png",
        "wire_bytes": 1000,
        "size": None,
        "state": state,
        "reason": None,
        "late": False,
    }
    out.update(extra)
    return out


def _snap(entries: list[dict] | None = None, session: str = "s1", features: bool = True) -> dict:
    snap: dict = {"event": "snapshot", "v": 1, "devices": []}
    if features:
        snap.update({"features": {"incoming": 1}, "session": session, "incoming": entries or []})
    return snap


# -- the rules ---------------------------------------------------------------------------


def test_three_images_finishing_out_of_order_keep_their_places() -> None:
    board = TileBoard()
    board.snapshot(_snap())
    for ms in (300, 100, 200):  # the daemon learns of them in any order
        board.event(_entry(ms, "sending"))
    assert [t.order[0] for t in board.ordered()] == [100, 200, 300]
    for ms in (200, 100, 300):
        board.event(_entry(ms, "arrived", size=5))
        assert [t.order[0] for t in board.ordered()] == [100, 200, 300]
    assert [t.state for t in board.ordered()] == ["arrived"] * 3


def test_two_senders_interleave_by_order_then_sender() -> None:
    board = TileBoard()
    board.snapshot(_snap())
    board.event(_entry(200, "sending", author="phone-1"))
    board.event(_entry(100, "sending", author="tablet-1"))
    board.event(_entry(200, "sending", author="laptop-2"))
    assert [(t.order[0], t.sender) for t in board.ordered()] == [
        (100, "tablet-1"), (200, "laptop-2"), (200, "phone-1"),
    ]


def test_a_state_never_goes_back_and_final_is_final() -> None:
    board = TileBoard()
    board.snapshot(_snap())
    assert board.event(_entry(1, "writing"))[0][0] == "new"
    assert board.event(_entry(1, "forwarding")) == []
    assert board.tiles["1.0.tablet-1"].state == "writing"
    assert board.event(_entry(1, "failed", reason="write_failed"))[0][0] == "failed"
    assert board.event(_entry(1, "arrived")) == []
    assert board.tiles["1.0.tablet-1"].reason == "write_failed"


def test_timed_out_comes_back_to_life_and_arrives_late() -> None:
    board = TileBoard()
    board.snapshot(_snap())
    board.event(_entry(1, "sending"))
    board.event(_entry(1, "timed_out", reason="no_frame"))
    assert board.event(_entry(1, "forwarding"))[0][0] == "revived"
    change = board.event(_entry(1, "arrived", late=True))
    assert change[0][1].late is True and change[0][1].history == [
        "sending", "timed_out", "forwarding", "arrived",
    ]


def test_clipsync_restarting_ends_missing_tiles_and_the_replay_revives_its_tile() -> None:
    board = TileBoard()
    board.snapshot(_snap(session="s1"))
    board.event(_entry(1, "sending"))
    board.event(_entry(2, "forwarding"))
    # clipsync restarted: a new session; its snapshot knows only the hub's replay of clip 2.
    changes = board.snapshot(_snap([_entry(2, "forwarding", session="s2")], session="s2"))
    assert ("timed_out", board.tiles["1.0.tablet-1"]) in changes
    assert board.tiles["1.0.tablet-1"].reason == RESTARTED
    assert board.tiles["2.0.tablet-1"].state == "forwarding"
    board.event(_entry(1, "forwarding", session="s2"))
    assert board.tiles["1.0.tablet-1"].state == "forwarding"
    board.event(_entry(1, "arrived", session="s2"))
    assert board.tiles["1.0.tablet-1"].late is True  # this reader had ended it


def test_a_reconnect_to_the_same_session_drops_what_it_no_longer_lists() -> None:
    board = TileBoard()
    board.snapshot(_snap())
    board.event(_entry(1, "sending"))
    board.event(_entry(2, "arrived"))
    changes = board.snapshot(_snap([], session="s1"))
    assert [what for what, _ in changes] == ["dropped"]
    assert list(board.tiles) == ["2.0.tablet-1"]  # an ended tile stays until dismissed
    assert board.dismiss("2.0.tablet-1") and board.tiles == {}


def test_clipsync_gone_ends_the_tiles_in_progress() -> None:
    board = TileBoard()
    board.snapshot(_snap())
    board.event(_entry(1, "sending"))
    board.event(_entry(2, "arrived"))
    changes = board.lost()
    assert [(w, t.id) for w, t in changes] == [("timed_out", "1.0.tablet-1")]
    assert board.dismiss("2.0.tablet-1")
    assert not board.dismiss("nope")


def test_an_old_daemon_shows_nothing() -> None:
    board = TileBoard()
    assert board.snapshot(_snap(features=False)) == []
    assert board.supported is False


def test_later_versions_and_other_events_are_skipped() -> None:
    board = TileBoard()
    board.snapshot(_snap())
    assert board.event(_entry(1, "sending", v=2)) == []
    assert board.event({"event": "roster", "v": 1}) == []
    assert board.event({"event": "incoming", "v": 1}) == []
    assert board.tiles == {}


def test_an_unknown_state_counts_as_in_progress() -> None:
    board = TileBoard()
    board.snapshot(_snap())
    board.event(_entry(1, "queued_somewhere_new"))
    assert board.tiles["1.0.tablet-1"].waiting


# -- the client against scripts/fake_incoming_feed.py ------------------------------------


def _fake(tmp_path: Path, scenario: str):
    path = tmp_path / scenario / "control.sock"
    proc = subprocess.Popen(
        [sys.executable, "-I", str(REPO / "scripts" / "fake_incoming_feed.py"),
         "--socket", str(path), "--scenario", scenario],
        stdout=subprocess.PIPE, text=True,
    )
    assert proc.stdout is not None and "fake incoming feed" in proc.stdout.readline()
    return proc, path


def _watch_until(path: Path, done, timeout: float = 30.0) -> tuple[TileBoard, list[str]]:
    notes: list[str] = []
    seen: dict = {}
    deadline = time.monotonic() + timeout

    def on(board, changes, note):
        seen["board"] = board
        if note:
            notes.append(note)

    code = watch(path, on, stop=lambda: "board" in seen and done(seen["board"]) or time.monotonic() > deadline)
    assert code == 0
    assert time.monotonic() <= deadline, notes
    return seen["board"], notes


def test_the_client_follows_three_images_out_of_order(tmp_path: Path) -> None:
    proc, path = _fake(tmp_path, "three")
    try:
        board, _ = _watch_until(path, lambda b: len(b.tiles) == 3 and all(t.ended for t in b.tiles.values()))
        tiles = board.ordered()
        assert [t.order for t in tiles] == sorted(t.order for t in tiles)
        assert [t.state for t in tiles] == ["arrived"] * 3
    finally:
        proc.terminate()
        proc.wait(5)


def test_the_client_rides_out_a_restart(tmp_path: Path) -> None:
    proc, path = _fake(tmp_path, "restart")
    try:
        board, notes = _watch_until(
            path, lambda b: any(t.state == "arrived" for t in b.tiles.values())
        )
        assert any(n.startswith("reconnected") or n.startswith("clipsync is back") for n in notes)
        (tile,) = board.tiles.values()
        assert tile.state == "arrived"
    finally:
        proc.terminate()
        proc.wait(5)


def test_the_client_prints_text_and_json(tmp_path: Path) -> None:
    proc, path = _fake(tmp_path, "one")
    try:
        time.sleep(0.3)  # into the scenario, so the snapshot may already list it
        out = io.StringIO()
        assert main(["--socket", str(path), "--once"], out=out) == 0
        assert "connected, session" in out.getvalue()
    finally:
        proc.terminate()
        proc.wait(5)
    proc, path = _fake(tmp_path, "failed")
    try:
        out = io.StringIO()
        thread = threading.Thread(
            target=main, args=(["--socket", str(path), "--json", "--no-reconnect"],), kwargs={"out": out},
            daemon=True,
        )
        thread.start()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and out.getvalue().count('"failed"') < 6:
            time.sleep(0.05)
        lines = [json.loads(x) for x in out.getvalue().splitlines()]
        failed = [x for x in lines if x.get("change") == "failed"]
        assert {x["tile"]["reason"] for x in failed} >= {"superseded", "rejected", "too_large"}
        assert all(set(x) == {"change", "tile", "tiles"} for x in lines if "change" in x)
    finally:
        proc.terminate()
        proc.wait(5)


def test_the_client_says_when_clipsync_is_absent_or_old(tmp_path: Path) -> None:
    out = io.StringIO()
    assert main(["--socket", str(tmp_path / "none.sock"), "--once"], out=out) == 2
    assert "not running" in out.getvalue()
    proc, path = _fake(tmp_path, "old")
    try:
        out = io.StringIO()
        assert main(["--socket", str(path), "--once"], out=out) == 4
        assert "no incoming feed" in out.getvalue()
    finally:
        proc.terminate()
        proc.wait(5)


def test_the_cli_entry_points_run_the_client(tmp_path: Path) -> None:
    for module in ("clipsync.cli", "clipsync.daemon"):
        done = subprocess.run(
            [sys.executable, "-m", module, "incoming", "--socket", str(tmp_path / "x.sock"), "--once"],
            cwd=REPO, capture_output=True, text=True, timeout=30,
        )
        assert done.returncode == 2 and "not running" in done.stdout, (module, done.stdout, done.stderr)


# -- the client against real daemons on a real hub ---------------------------------------


def test_the_client_shows_a_real_image_from_sending_to_arrived(pair, tmp_path: Path) -> None:  # noqa: F811
    _wait_coming_ready(pair)
    daemon = pair.daemons["laptop"]
    path = tmp_path / "run" / "control.sock"
    server = ControlServer(path, daemon.handle_control, daemon.open_subscription)
    server.start()
    seen: list[str] = []
    result: dict = {}

    def on(board, changes, note):
        result["board"] = board
        seen.extend(tile.state for _what, tile in changes)

    stop = threading.Event()
    thread = threading.Thread(target=lambda: watch(path, on, stop=stop.is_set), daemon=True)
    try:
        thread.start()
        pair.pump(lambda: "board" in result)
        pair.clips["phone"].set_payload(image_payload(_image(2_000_000), "image/png"))
        pair.pump(lambda: "arrived" in seen)
    finally:
        stop.set()
        server.close()
        thread.join(5)
    assert seen == ["sending", "forwarding", "writing", "arrived"]
    (tile,) = result["board"].tiles.values()
    assert tile.sender == "phone" and tile.sender_name == "Phone" and tile.size == 2_000_000
