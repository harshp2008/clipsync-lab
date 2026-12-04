"""The cross-language wire vectors still match the Python implementation."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path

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
