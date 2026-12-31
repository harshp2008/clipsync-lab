"""The cross-language wire vectors still match the Python implementation."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import subprocess
import sys
from pathlib import Path

import zlib

import pytest
from cryptography.fernet import Fernet

from clipsync.protocol import decode_frame
from meshcore.crypto import GroupCipher
from meshcore.discovery import decode_beacon
from meshcore.messages import decode_control, decode_state_frame

ROOT = Path(__file__).resolve().parents[1]
VECTORS = json.loads(
    (ROOT / "tests" / "vectors" / "clipsync_wire_v1.json").read_text(encoding="utf-8")
)


def raw(text: str) -> bytes:
    return base64.b64decode(text)


def test_vector_file_matches_a_fresh_generation() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "gen_wire_vectors.py"), "--check"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("case", VECTORS["fernet"], ids=lambda c: c["name"])
def test_fernet_vector_encrypts_and_decrypts(case: dict) -> None:
    plaintext = raw(case["plaintext_b64"])
    token = case["ciphertext"].encode("ascii")
    made = Fernet(case["key"])._encrypt_from_parts(
        plaintext, case["timestamp"], bytes.fromhex(case["nonce_hex"])
    )
    assert made == token
    assert GroupCipher(case["key"]).decrypt(token) == plaintext


@pytest.mark.parametrize("case", VECTORS["messages"], ids=lambda c: c["name"])
def test_message_vector_decodes(case: dict) -> None:
    msg = decode_frame(raw(case["frame_b64"]))
    body = (
        msg.payload.text.encode("utf-8") if msg.payload.kind == "text" else msg.payload.data
    )
    assert (msg.origin, msg.seq, msg.msg_id) == (case["origin"], case["seq"], case["msg_id"])
    assert (msg.payload.kind, msg.payload.mime) == (case["kind"], case["mime"])
    assert body == raw(case["body_b64"])
    assert msg.content_hash == case["content_hash"]


@pytest.mark.parametrize("case", VECTORS["state_frames"], ids=lambda c: c["name"])
def test_state_frame_vector_decodes_and_decrypts(case: dict) -> None:
    key, version, body = decode_state_frame(raw(case["frame_b64"]))
    assert key == case["key"]
    assert (version.wall_ms, version.counter, version.author) == (
        case["wall_ms"],
        case["counter"],
        case["author"],
    )
    plaintext = GroupCipher(case["fernet_key"]).decrypt(body)
    assert decode_frame(plaintext).origin == "phone"


def _png_rows(data: bytes) -> bytes:
    """Concatenated IDAT data of a PNG, inflated."""
    pos, idat = 8, b""
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        if kind == b"IDAT":
            idat += data[pos + 8 : pos + 8 + length]
        pos += 12 + length
    return zlib.decompress(idat)


@pytest.mark.parametrize("case", VECTORS["image_blobs"], ids=lambda c: c["name"])
def test_image_blob_vector_is_a_real_png_through_the_whole_chain(case: dict) -> None:
    key, version, body = decode_state_frame(raw(case["state_frame_b64"]))
    assert key == "clipboard"
    assert (version.wall_ms, version.counter, version.author) == (
        case["wall_ms"],
        case["counter"],
        case["author"],
    )
    assert body == case["token"].encode("ascii")
    made = Fernet(case["fernet_key"])._encrypt_from_parts(
        raw(case["frame_b64"]), case["timestamp"], bytes.fromhex(case["nonce_hex"])
    )
    assert made == body
    plaintext = GroupCipher(case["fernet_key"]).decrypt(body)
    assert plaintext == raw(case["frame_b64"])
    msg = decode_frame(plaintext)
    data = msg.payload.data
    assert (msg.origin, msg.seq, msg.msg_id) == (case["origin"], case["seq"], case["msg_id"])
    assert (msg.payload.kind, msg.payload.mime) == ("image", case["mime"])
    assert data == raw(case["body_b64"])
    assert hashlib.sha256(data).hexdigest() == case["sha256"]
    assert msg.content_hash == case["content_hash"]
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (case["width"], case["height"])
    assert len(_png_rows(data)) == case["height"] * (1 + 3 * case["width"])


def test_control_vectors_decode() -> None:
    control = VECTORS["control"]
    kind, hello = decode_control(control["hello_named_group"])
    assert (kind, hello.group_id, hello.will_hub) == ("hello", "family-a", False)
    assert decode_control(control["hello_default_group"])[1].group_id == "default"
    assert decode_control(control["state_sync"])[0] == "state_sync"
    assert decode_control(control["leaving"])[0] == "leaving"


def test_beacon_vector_authenticates() -> None:
    case = VECTORS["beacon"]
    datagram = case["datagram"].encode("utf-8")
    ts = json.loads(case["datagram"])["ts"]
    beacon = decode_beacon(datagram, case["token"], now=ts)
    assert beacon is not None
    assert (beacon.group, beacon.device_id, beacon.port) == (
        case["group"],
        case["device_id"],
        case["port"],
    )
    assert decode_beacon(datagram, "another-token", now=ts) is None


def test_library_vectors_decode() -> None:
    """Plan Part 1a: both ack versions and an event frame (the Kotlin side reads the v1 ones)."""
    from meshcore.delivery import decode_ack
    from meshcore.messages import decode_state_frame_ex

    lib = VECTORS["library"]
    for name in ("held_v1", "held_v2", "ack_v2_from_hub"):
        kind, payload = decode_control(lib[name])
        event = decode_ack(kind, payload)
        assert event is not None and event["id"].author == "laptop", name
    assert json.loads(lib["held_v1"])["type"] == "clip_held"
    assert json.loads(lib["held_v2"])["type"] == "held"
    frame = decode_state_frame_ex(raw(lib["event_frame_b64"]))
    assert frame.is_event and frame.ttl == 600 and frame.to == ("laptop",)
    assert frame.body == b"opaque-body"
