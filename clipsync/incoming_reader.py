"""A reader of the ``incoming`` feed, and ``clipsync incoming``, the test client that prints it.

``docs/design/incoming-status-feed.md`` sections 4 and 6; how to use it:
``docs/design/incoming-feed-readers.md``. This is the reference reader: it applies the rules a
placeholder UI (Win11Clip) needs, so a reader can be checked against it line by line:

* tiles sort by the sender's order, ``[order[0], order[1], from.id]``, and an item that arrives
  keeps its place;
* a state never goes back, ``arrived`` and ``failed`` are final, a ``timed_out`` tile comes back
  to life if the same id moves again (and then arrives ``late``);
* on (re)connect the snapshot decides: a tile in progress that it does not list is dropped, or,
  when the ``session`` changed (clipsync restarted), ends ``timed_out`` ``clipsync_restarted``;
* when clipsync goes away for more than 5 s, the tiles in progress end the same way; the client
  keeps retrying with back-off (1, 2, 4 ... 30 s) and says so once per change of state;
* a ``lagged`` event means "reconnect now for a fresh snapshot".

``clipsync incoming`` prints one line per change, then the tiles in order. ``--json`` prints the
same as JSON lines instead, for scripts. It only reads: it never writes the clipboard and never
prints clip content (the feed has none).

Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence, TextIO

__all__ = [
    "READER_VERSION",
    "RECONNECT_GRACE_S",
    "Tile",
    "TileBoard",
    "main",
    "watch",
]

# The highest feed version this reader understands (``features.incoming``, event ``v``).
READER_VERSION = 1
# How long tiles in progress wait for clipsync to come back (design section 6).
RECONNECT_GRACE_S = 5.0
BACKOFF_S = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)

IN_PROGRESS = ("sending", "forwarding", "writing")
FINAL = ("arrived", "failed")
_RANK = {"sending": 0, "forwarding": 1, "writing": 2}
RESTARTED = "clipsync_restarted"


@dataclass
class Tile:
    """One placeholder, as a reader would draw it."""

    id: str
    sender: str
    sender_name: str | None
    order: tuple[int, int]
    kind: str
    state: str
    mime: str | None = None
    wire_bytes: int | None = None
    size: int | None = None
    reason: str | None = None
    late: bool = False
    written: bool | None = None
    session: str | None = None
    revived: bool = False
    history: list[str] = field(default_factory=list)

    @property
    def sort_key(self) -> tuple[int, int, str]:
        return (self.order[0], self.order[1], self.sender)

    @property
    def ended(self) -> bool:
        return self.state in FINAL

    @property
    def waiting(self) -> bool:
        """Still a placeholder (a state this reader does not know counts as in progress)."""
        return self.state not in FINAL and self.state != "timed_out"

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "from": self.sender,
            "name": self.sender_name,
            "order": list(self.order),
            "kind": self.kind,
            "state": self.state,
            "mime": self.mime,
            "wire_bytes": self.wire_bytes,
            "size": self.size,
            "reason": self.reason,
            "late": self.late,
            "written": self.written,
        }


Change = tuple[str, Tile]  # (what happened, the tile after it)


class TileBoard:
    """The tiles of one reader. Feed it the snapshot and the events; read ``ordered()``.

    Each method returns the changes it made, as ``(what, tile)`` pairs, ``what`` being
    ``new``, the tile's new state, ``revived`` or ``dropped``.
    """

    def __init__(self) -> None:
        self.tiles: dict[str, Tile] = {}
        self.session: str | None = None
        self.supported: bool | None = None  # None until a snapshot was read

    # -- input -----------------------------------------------------------------------

    def snapshot(self, snap: dict[str, Any]) -> list[Change]:
        version = (snap.get("features") or {}).get("incoming")
        self.supported = type(version) is int and version >= 1
        changes: list[Change] = []
        if not self.supported:
            # An old daemon: no placeholders at all (design section 4.1).
            for tile in list(self.tiles.values()):
                if tile.waiting:
                    changes.extend(self._end(tile, "timed_out", RESTARTED))
            return changes
        session = snap.get("session")
        restarted = self.session is not None and session != self.session
        self.session = session
        listed: set[str] = set()
        for entry in snap.get("incoming") or []:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                listed.add(entry["id"])
                changes.extend(self.event(entry))
        for tile in list(self.tiles.values()):
            if tile.id in listed or not tile.waiting:
                continue
            if restarted:
                changes.extend(self._end(tile, "timed_out", RESTARTED))
            else:
                del self.tiles[tile.id]
                changes.append(("dropped", tile))
        return changes

    def event(self, ev: dict[str, Any]) -> list[Change]:
        """One ``incoming`` event (or a snapshot entry). Other events are ignored."""
        if ev.get("event", "incoming") != "incoming":
            return []
        v = ev.get("v")
        if type(v) is not int or v > READER_VERSION:
            return []  # a later version: skip (design section 9)
        key = ev.get("id")
        state = ev.get("state")
        if not isinstance(key, str) or not isinstance(state, str):
            return []
        sender = ev.get("from") or {}
        order = ev.get("order") or [0, 0]
        tile = self.tiles.get(key)
        what: str
        if tile is None:
            tile = Tile(
                id=key,
                sender=str(sender.get("id") or ""),
                sender_name=sender.get("name"),
                order=(int(order[0]), int(order[1])),
                kind=str(ev.get("kind") or "unknown"),
                state=state,
            )
            self.tiles[key] = tile
            what = "new"
        elif tile.ended:
            return []  # final
        elif tile.state == "timed_out":
            if state == "timed_out":
                return []
            what = "revived"
        elif state == tile.state:
            what = ""  # same state again: only fields may change
        elif state in _RANK and tile.state in _RANK and _RANK[state] < _RANK[tile.state]:
            return []  # never back
        else:
            what = state
        tile.state = state
        tile.kind = str(ev.get("kind") or tile.kind)
        tile.mime = ev.get("mime", tile.mime)
        tile.wire_bytes = ev.get("wire_bytes", tile.wire_bytes)
        tile.size = ev.get("size", tile.size)
        tile.reason = ev.get("reason")
        if what == "revived":
            tile.revived = True
        # The daemon marks late what it timed out itself; a tile this reader ended (clipsync
        # restarted) and that then arrives is late too.
        tile.late = bool(ev.get("late", False)) or (state == "arrived" and tile.revived)
        tile.written = ev.get("written", tile.written)
        tile.session = ev.get("session", tile.session)
        if tile.sender_name is None:
            tile.sender_name = sender.get("name")
        if not what:
            return []
        tile.history.append(state)
        return [(what, tile)]

    def lost(self) -> list[Change]:
        """clipsync has been gone longer than the grace: the tiles in progress end."""
        changes: list[Change] = []
        for tile in list(self.tiles.values()):
            if tile.waiting:
                changes.extend(self._end(tile, "timed_out", RESTARTED))
        return changes

    def dismiss(self, key: str) -> bool:
        """The user dismissed an ended tile (a reader's own action; never sent to clipsync)."""
        tile = self.tiles.get(key)
        if tile is None or tile.waiting:
            return False
        del self.tiles[key]
        return True

    # -- output ----------------------------------------------------------------------

    def ordered(self) -> list[Tile]:
        return sorted(self.tiles.values(), key=lambda t: t.sort_key)

    def _end(self, tile: Tile, state: str, reason: str) -> list[Change]:
        tile.state = state
        tile.reason = reason
        tile.history.append(state)
        return [(state, tile)]


# -- the client ----------------------------------------------------------------------


def _lines(conn: socket.socket) -> Iterable[str]:
    reader = conn.makefile("r", encoding="utf-8", newline="\n")
    for text in reader:
        yield text


def watch(
    path: Path,
    on_changes: Callable[[TileBoard, list[Change], str | None], None],
    *,
    reconnect: bool = True,
    once: bool = False,
    stop: Callable[[], bool] = lambda: False,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> int:
    """Follow the feed at ``path`` until ``stop()``, the stream ends (no ``reconnect``), or,
    with ``once``, after the snapshot. ``on_changes(board, changes, note)`` gets every batch
    of changes; ``note`` is a one-line remark about the connection (or None).

    Returns 0, or 2 when clipsync is not running and ``reconnect`` is off, or 4 when it has
    no incoming feed (an old daemon) or refused the stream.
    """
    board = TileBoard()
    attempt = 0
    gone_since: float | None = None
    said_gone = False
    while not stop():
        try:
            conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            conn.settimeout(5.0)
            conn.connect(str(path))
        except OSError:
            conn.close()
            if not reconnect:
                on_changes(board, [], "clipsync is not running")
                return 2
            now = monotonic()
            if gone_since is None:
                gone_since = now
            if not said_gone:
                on_changes(board, [], f"waiting for clipsync at {path}")
                said_gone = True
            if now - gone_since < RECONNECT_GRACE_S:
                sleep(0.25)  # within the grace: try often, the tiles stay as they are
                continue
            changes = board.lost()
            if changes:
                on_changes(board, changes, "clipsync is gone: tiles in progress ended")
            sleep(BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)])
            attempt += 1
            continue
        try:
            conn.sendall(b"subscribe\n")
            conn.settimeout(None)
            first = True
            for text in _lines(conn):
                if first and text[:1].isdigit():
                    on_changes(board, [], f"clipsync refused: {text.partition(' ')[2].strip()}")
                    return 4
                try:
                    ev = json.loads(text)
                except ValueError:
                    continue
                if first:
                    first = False
                    changes = board.snapshot(ev)
                    note = None
                    if said_gone:
                        note = f"clipsync is back, session {board.session}"
                    elif gone_since is not None:
                        note = f"reconnected, session {board.session}"
                    if not board.supported:
                        on_changes(board, changes, "this clipsync has no incoming feed (features.incoming missing)")
                        return 4
                    on_changes(board, changes, note or f"connected, session {board.session}")
                    attempt = 0
                    gone_since = None
                    said_gone = False
                    if once:
                        return 0
                    continue
                if ev.get("event") == "lagged":
                    on_changes(board, [], "fell behind: reconnecting for a fresh snapshot")
                    break
                changes = board.event(ev)
                if changes:
                    on_changes(board, changes, None)
                if stop():
                    return 0
        except OSError:
            pass
        finally:
            conn.close()
        if not reconnect:
            on_changes(board, [], "the stream ended")
            return 0
        if gone_since is None:
            gone_since = monotonic()
    return 0


def _mb(n: int | None) -> str:
    if n is None:
        return "?"
    if n < 1000:
        return f"{n} B"
    if n < 1_000_000:
        return f"{n / 1000:.0f} kB"
    return f"{n / 1_000_000:.1f} MB"


def _text_printer(out: TextIO) -> Callable[[TileBoard, list[Change], str | None], None]:
    def show(board: TileBoard, changes: list[Change], note: str | None) -> None:
        stamp = time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"
        if note:
            out.write(f"{stamp}  -- {note}\n")
        for what, tile in changes:
            extra = ""
            if tile.state in IN_PROGRESS:
                extra = f"  {_mb(tile.wire_bytes)} on the wire"
            elif tile.state == "arrived":
                extra = f"  {_mb(tile.size)}" + ("  late" if tile.late else "")
                if tile.written is False:
                    extra += "  (already on the clipboard)"
            elif tile.reason:
                extra = f"  {tile.reason}"
            name = tile.sender_name or tile.sender
            out.write(f"{stamp}  {what:<10} {tile.id}  {name}  {tile.kind}  {tile.state}{extra}\n")
        if changes:
            row = " | ".join(
                f"{i}. {t.sender_name or t.sender} {t.kind} {t.state}" for i, t in enumerate(board.ordered(), 1)
            )
            out.write(f"{' ' * len(stamp)}  tiles: {row or '(none)'}\n")
        out.flush()

    return show


def _json_printer(out: TextIO) -> Callable[[TileBoard, list[Change], str | None], None]:
    def show(board: TileBoard, changes: list[Change], note: str | None) -> None:
        if note:
            out.write(json.dumps({"note": note, "session": board.session}) + "\n")
        for what, tile in changes:
            out.write(
                json.dumps(
                    {
                        "change": what,
                        "tile": tile.as_dict(),
                        "tiles": [t.id for t in board.ordered()],
                    }
                )
                + "\n"
            )
        out.flush()

    return show


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    """``clipsync incoming [--socket PATH] [--json] [--once] [--no-reconnect]``."""
    from .control import SOCKET_ENV, socket_path

    parser = argparse.ArgumentParser(
        prog="clipsync incoming",
        description="Print the incoming feed (clips on their way to this device) as "
        "placeholder tiles in the sender's order. Read only. "
        "Reference: docs/design/incoming-feed-readers.md.",
        epilog="Exit codes: 0 ok, 2 daemon not running (with --once or --no-reconnect), "
        "4 no incoming feed (an old daemon) or another error.",
    )
    parser.add_argument("--socket", help=f"control socket (default: ${SOCKET_ENV} or the runtime dir)")
    parser.add_argument("--json", action="store_true", help="one JSON line per change instead of text")
    parser.add_argument("--once", action="store_true", help="print the tiles of the snapshot and exit")
    parser.add_argument("--no-reconnect", action="store_true", help="exit when the stream ends")
    try:
        args = parser.parse_args(list(sys.argv[2:] if argv is None else argv))
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 4
    out = sys.stdout if out is None else out
    path = Path(args.socket) if args.socket else socket_path()
    if path is None:
        sys.stderr.write("clipsync incoming: daemon not running (XDG_RUNTIME_DIR is not set)\n")
        return 2
    printer = _json_printer(out) if args.json else _text_printer(out)

    def show(board: TileBoard, changes: list[Change], note: str | None) -> None:
        if args.once and board.supported and not changes and not args.json:
            note = (note or "") + " (no clips on their way)"
        printer(board, changes, note)

    try:
        return watch(path, show, reconnect=not (args.once or args.no_reconnect), once=args.once)
    except (KeyboardInterrupt, BrokenPipeError):
        return 0
