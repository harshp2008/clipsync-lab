"""Known-device roster, colours and status messages (meshcore/status.py, messages.py).

Part A of the status/routing run: the group remembers every device with a stable colour
that is never blue, green, yellow or grey; ``to``/``mime`` in the state header and ``kind``
in the hello are optional and invisible to code that does not know them.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from meshcore.coordination import StateVersion
from meshcore.messages import (
    CONTROL_STATUS_FLOW,
    CONTROL_STATUS_ROSTER,
    Hello,
    decode_control,
    decode_hello,
    decode_state_frame,
    decode_state_frame_ex,
    encode_hello,
    encode_state_frame,
)
from meshcore.status import (
    KINDS,
    PALETTE,
    RESERVED_COLORS,
    KnownDevices,
    decode_status,
    encode_status_flow,
    encode_status_roster,
    encode_status_sub,
    infer_kind,
)


class Clock:
    def __init__(self, start: int = 1_000_000) -> None:
        self.now = start

    def __call__(self) -> int:
        self.now += 10
        return self.now


# -- the palette ---------------------------------------------------------------


def test_the_palette_has_six_names_and_none_of_the_reserved_colours() -> None:
    assert len(PALETTE) == 6
    assert len(set(PALETTE)) == 6
    assert PALETTE[:4] == ("purple", "teal", "coral", "pink")
    for name in PALETTE:
        assert name.isalpha() and name == name.lower(), "names, not hex values"
        assert name not in RESERVED_COLORS
    assert {"blue", "green", "yellow", "grey", "gray", "amber"} <= set(RESERVED_COLORS)


def test_the_documented_palette_matches_the_code() -> None:
    doc = (Path(__file__).resolve().parents[1] / "docs" / "design" / "status-protocol.md").read_text()
    for index, name in enumerate(PALETTE):
        assert f"| {index} | {name} |" in doc, f"status-protocol.md must list {index} = {name}"


# -- colours -------------------------------------------------------------------


def test_colours_are_distinct_while_free_and_stable_forever() -> None:
    known = KnownDevices(clock=Clock())
    ids = [f"device-{n}" for n in range(6)]
    for device_id in ids:
        known.observe(device_id, device_id.title(), None)
    colours = {d.id: d.color for d in known.entries()}
    assert sorted(colours.values()) == list(range(6)), "six devices, six different colours"
    # Seeing them again, in any order, with new names, changes nothing.
    for device_id in reversed(ids):
        known.observe(device_id, "renamed", "phone")
        known.mark_seen(device_id)
    assert {d.id: d.color for d in known.entries()} == colours
    # A seventh device reuses the least used colour, and nobody else moves.
    known.observe("seventh", "Seventh", None)
    assert {d.id: d.color for d in known.entries() if d.id in colours} == colours
    assert known.get("seventh").color in range(6)


def test_a_device_that_is_offline_for_a_long_time_keeps_its_colour() -> None:
    clock = Clock()
    known = KnownDevices(clock=clock)
    known.observe("phone", "Phone", "phone")
    first = known.get("phone").color
    for n in range(10):
        known.observe(f"other-{n}", "x", None)
    known.mark_seen("other-3")
    assert known.get("phone").color == first


def test_colours_survive_a_restart_and_the_file_is_private(tmp_path: Path) -> None:
    path = tmp_path / "state" / "known.json"
    known = KnownDevices(path, clock=Clock())
    for name in ("laptop", "phone", "tablet"):
        known.observe(name, name.title(), None)
    expected = {d.id: (d.color, d.name, d.kind) for d in known.entries()}
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600

    again = KnownDevices(path, clock=Clock(5_000_000))
    assert {d.id: (d.color, d.name, d.kind) for d in again.entries()} == expected
    # A device that arrives after the restart takes a free colour, not a used one.
    again.observe("newcomer", "Newcomer", None)
    assert again.get("newcomer").color not in {c for c, _, _ in expected.values()}


def test_a_damaged_file_is_ignored_not_fatal(tmp_path: Path) -> None:
    path = tmp_path / "known.json"
    path.write_text("{not json")
    known = KnownDevices(path)
    assert known.entries() == []
    known.observe("phone", "Phone", None)
    assert json.loads(path.read_text())["devices"][0]["id"] == "phone"


def test_online_is_live_and_not_stored(tmp_path: Path) -> None:
    path = tmp_path / "known.json"
    known = KnownDevices(path, clock=Clock())
    known.observe("laptop", "Laptop", "laptop")
    known.observe("phone", "Phone", "phone")
    assert "online" not in path.read_text()
    view = {d["id"]: d for d in known.view(online={"laptop"})}
    assert view["laptop"]["online"] is True and view["phone"]["online"] is False
    assert set(view["phone"]) == {"id", "name", "kind", "color", "online", "last_seen"}


def test_merge_gives_every_copy_the_same_colours_whatever_the_order() -> None:
    # Two hubs handed out colours while they were apart (a device hub took over for a while).
    a = KnownDevices(clock=Clock(1_000))
    b = KnownDevices(clock=Clock(900_000))
    a.observe("phone", "Phone", "phone")
    a.observe("laptop", "Laptop", "laptop")
    b.observe("laptop", "Laptop", "laptop")
    b.observe("tablet", "Tablet", "phone")
    ab, ba = KnownDevices(), KnownDevices()
    ab.merge(a.to_json()), ab.merge(b.to_json())
    ba.merge(b.to_json()), ba.merge(a.to_json())
    assert {d.id: d.color for d in ab.entries()} == {d.id: d.color for d in ba.entries()}
    assert {d.id for d in ab.entries()} == {"phone", "laptop", "tablet"}
    # The colour assigned first wins: laptop keeps what the earlier copy (a) gave it.
    assert ab.get("laptop").color == a.get("laptop").color
    # Merging the same data again changes nothing.
    assert ab.merge(a.to_json()) is False


def test_merge_skips_bad_entries_and_caps_the_size() -> None:
    known = KnownDevices()
    junk = [None, "x", {"id": 5}, {"id": "ok", "name": "Ok", "kind": "phone", "color": 99, "last_seen": 1},
            {"id": "ok", "name": "Ok", "kind": "phone", "color": 1, "last_seen": -1},
            {"id": "good", "name": "Good", "kind": "nonsense", "color": 2, "last_seen": 5}]
    assert known.merge(junk) is True
    assert [d.id for d in known.entries()] == ["good"]
    assert known.get("good").kind == "other"
    many = [{"id": f"d{n}", "name": "x", "kind": "other", "color": n % 6, "last_seen": n} for n in range(200)]
    known.merge(many)
    assert len(known.entries()) <= 64


def test_kind_comes_from_the_hello_else_from_a_guess() -> None:
    assert infer_kind("phone", "Phone") == "phone"
    assert infer_kind("laptop", "Laptop") == "laptop"
    assert infer_kind("relay", "TV box hub") == "relay"
    assert infer_kind("x1", "Something") == "other"
    known = KnownDevices()
    known.observe("tab", "My tablet", None)
    assert known.get("tab").kind == "phone"  # guessed
    known.observe("tab", "My tablet", "laptop")
    assert known.get("tab").kind == "laptop"  # said so
    known.observe("tab", "My tablet", None)
    assert known.get("tab").kind == "laptop"  # a guess never overrides what it said
    assert set(KINDS) == {"phone", "tablet", "laptop", "relay", "other"}


# -- messages ------------------------------------------------------------------


def test_a_state_frame_without_to_or_mime_is_byte_for_byte_what_it_was() -> None:
    version = StateVersion(wall_ms=1, counter=0, author="laptop")
    plain = encode_state_frame("clipboard", version, b"body")
    header = json.loads(plain[len(b"\x00mc2s\x00") + 4 : -len(b"body")])
    assert set(header) == {"author", "hlc", "key", "v"}
    parsed = decode_state_frame_ex(plain)
    assert (parsed.to, parsed.mime) == (None, None)
    assert parsed.addressed_to("anyone") and parsed.addressed_to(None)


def test_to_and_mime_travel_in_the_clear_header_and_old_decoders_still_work() -> None:
    version = StateVersion(wall_ms=1, counter=0, author="laptop")
    frame = encode_state_frame("clipboard", version, b"body", to=["phone", "tablet"], mime="image/png")
    assert decode_state_frame(frame) == ("clipboard", version, b"body")
    parsed = decode_state_frame_ex(frame)
    assert parsed.to == ("phone", "tablet") and parsed.mime == "image/png"
    assert parsed.addressed_to("phone") and not parsed.addressed_to("third")
    assert not parsed.addressed_to(None), "a device whose id is unknown gets nothing addressed"
    empty = decode_state_frame_ex(encode_state_frame("clipboard", version, b"b", to=[]))
    assert empty.to == () and not empty.addressed_to("phone")


@pytest.mark.parametrize(
    "bad",
    [{"to": "phone"}, {"to": [1]}, {"to": [""]}, {"to": ["x"] * 33}, {"mime": "Text/Plain"},
     {"mime": "text"}, {"mime": 5}, {"mime": "a/" + "b" * 80}],
)
def test_a_malformed_to_or_mime_makes_the_frame_invalid(bad: dict) -> None:
    version = StateVersion(wall_ms=1, counter=0, author="laptop")
    good = encode_state_frame("clipboard", version, b"body")
    magic = len(b"\x00mc2s\x00")
    header = json.loads(good[magic + 4 : -4])
    header.update(bad)
    raw = json.dumps(header, sort_keys=True, separators=(",", ":")).encode()
    frame = good[:magic] + len(raw).to_bytes(4, "big") + raw + b"body"
    with pytest.raises(ValueError):
        decode_state_frame_ex(frame)


def test_the_encoder_refuses_what_the_decoder_would() -> None:
    version = StateVersion(wall_ms=1, counter=0, author="laptop")
    with pytest.raises(ValueError):
        encode_state_frame("clipboard", version, b"b", to=["x"] * 40)
    with pytest.raises(ValueError):
        encode_state_frame("clipboard", version, b"b", mime="TEXT")


def test_hello_kind_is_optional_and_unknown_kinds_are_ignored() -> None:
    assert "kind" not in encode_hello(Hello(device_id="a", name="A"))
    hello = Hello(device_id="a", name="A", kind="laptop")
    assert decode_hello(encode_hello(hello)).kind == "laptop"
    assert decode_hello({"device_id": "a", "name": "A", "kind": "toaster"}).kind is None
    assert decode_hello({"device_id": "a", "name": "A"}).kind is None


def test_status_messages_round_trip_and_unknown_versions_are_ignored() -> None:
    devices = [{"id": "phone", "name": "Phone", "kind": "phone", "color": 1, "online": True, "last_seen": 5}]
    text = encode_status_roster(
        you="laptop", hub={"id": "relay", "name": "TV box", "role": "relay"}, devices=devices, now_ms=7
    )
    kind, data = decode_control(text)
    assert kind == CONTROL_STATUS_ROSTER
    event = decode_status(kind, data)
    assert event["devices"] == devices and event["hub"]["role"] == "relay" and event["you"] == "laptop"

    out = decode_status(*decode_control(encode_status_flow(
        direction="out", peers=["phone"], mime="text/plain", nbytes=12, now_ms=9)))
    assert out == {"event": "flow", "v": 1, "dir": "out", "to": ["phone"], "mime": "text/plain", "bytes": 12, "time": 9}
    inn = decode_status(*decode_control(encode_status_flow(
        direction="in", peers="laptop", mime=None, nbytes=3, now_ms=9)))
    assert inn["from"] == "laptop" and inn["mime"] is None

    future = json.loads(text)
    future["v"] = 2
    assert decode_status(CONTROL_STATUS_ROSTER, future) is None
    broken = json.loads(text)
    broken["devices"] = "no"
    assert decode_status(CONTROL_STATUS_ROSTER, broken) is None
    assert decode_status(CONTROL_STATUS_FLOW, {"v": 1, "dir": "sideways", "bytes": 1}) is None
    kind, sub = decode_control(encode_status_sub([{"id": "x"}]))
    assert sub["known"] == [{"id": "x"}]


def test_no_status_message_can_carry_content() -> None:
    """The encoders take ids, a mime type, a size and a time. There is no field for a value."""
    text = encode_status_flow(direction="out", peers=["phone"], mime="text/plain", nbytes=12, now_ms=1)
    assert set(json.loads(text)) == {"type", "v", "dir", "mime", "bytes", "time", "to"}
