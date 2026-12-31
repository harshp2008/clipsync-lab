#!/usr/bin/env python3
"""Generate tests/vectors/clipsync_wire_v1.json from the Python implementation.

The file is the contract any other client (the Android app) must reproduce. It is
deterministic: fixed IVs, timestamps and ids. Every key and token in it is a
public, test-only value and must never be used for a real group.

    python3 scripts/gen_wire_vectors.py          # rewrite the file
    python3 scripts/gen_wire_vectors.py --check  # exit 1 if it is out of date
"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clipsync.protocol import (  # noqa: E402
    ClipMessage,
    encode_frame,
    image_payload,
    text_payload,
)
from meshcore.coordination import StateVersion  # noqa: E402
from meshcore.discovery import encode_beacon  # noqa: E402
from meshcore.messages import (  # noqa: E402
    Hello,
    encode_hello_message,
    encode_leaving,
    encode_state_frame,
    encode_state_sync,
)

OUTPUT = ROOT / "tests" / "vectors" / "clipsync_wire_v1.json"

TEST_KEY = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")
TEST_TOKEN = "test-only-token-not-secret"
TIMESTAMP = 1796400000
# 1x1 PNG header bytes are enough: the protocol never decodes images.
TINY_IMAGE = bytes.fromhex("89504e470d0a1a0a") + bytes(range(256))


def stored_png(width: int, height: int) -> bytes:
    """A real RGB PNG whose bytes do not depend on the zlib version.

    The pixels go in stored (uncompressed) deflate blocks written by hand; only
    CRC-32 and Adler-32 are computed, and those are fixed functions.
    """
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter: none
        for x in range(width):
            raw += bytes(((x * 5 + y) % 256, (y * 7) % 256, (x * 3 + y * 2) % 256))
    deflate = bytearray(b"\x78\x01")
    for start in range(0, len(raw), 65535):
        block = bytes(raw[start : start + 65535])
        final = 1 if start + 65535 >= len(raw) else 0
        deflate += bytes([final]) + struct.pack("<HH", len(block), len(block) ^ 0xFFFF) + block
    deflate += struct.pack(">I", zlib.adler32(bytes(raw)) & 0xFFFFFFFF)

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", bytes(deflate))
        + chunk(b"IEND", b"")
    )


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def fernet_token(plaintext: bytes, iv: bytes) -> str:
    # The public encrypt() picks a random IV; the vectors need a fixed one.
    return Fernet(TEST_KEY)._encrypt_from_parts(plaintext, TIMESTAMP, iv).decode("ascii")


def fernet_cases() -> list[dict]:
    plaintexts = [
        ("empty", b""),
        ("short", b"hello"),
        ("one_below_block", b"a" * 15),
        ("exact_block", b"b" * 16),
        ("one_above_block", b"c" * 17),
        ("utf8", "namaste नमस्ते \U0001f4cb".encode("utf-8")),
        ("all_byte_values", bytes(range(256))),
    ]
    cases = []
    for index, (name, plaintext) in enumerate(plaintexts):
        iv = bytes((index * 16 + i) % 256 for i in range(16))
        cases.append(
            {
                "name": name,
                "key": TEST_KEY,
                "nonce_hex": iv.hex(),
                "timestamp": TIMESTAMP,
                "plaintext_b64": b64(plaintext),
                "ciphertext": fernet_token(plaintext, iv),
            }
        )
    return cases


def messages() -> list[tuple[str, ClipMessage]]:
    payloads = [
        ("text_ascii", text_payload("probe-123")),
        ("text_unicode_and_escapes", text_payload('line1\nline2\t"q" \\ <a&b> \x01 नमस्ते \U0001f4cb')),
        ("text_html", text_payload("<b>bold</b>", "text/html")),
        ("image_png", image_payload(TINY_IMAGE, "image/png")),
    ]
    return [
        (
            name,
            ClipMessage(
                origin="phone",
                seq=1796400000123 + index,
                payload=payload,
                msg_id=f"{index + 1:032x}",
                created_at=1796400000.5,
            ),
        )
        for index, (name, payload) in enumerate(payloads)
    ]


def message_cases() -> list[dict]:
    cases = []
    for name, msg in messages():
        payload = msg.payload
        body = payload.text.encode("utf-8") if payload.kind == "text" else payload.data
        cases.append(
            {
                "name": name,
                "origin": msg.origin,
                "seq": msg.seq,
                "msg_id": msg.msg_id,
                "created_at": msg.created_at,
                "kind": payload.kind,
                "mime": payload.mime,
                "body_b64": b64(body),
                "content_hash": msg.content_hash,
                "frame_b64": b64(encode_frame(msg)),
            }
        )
    return cases


def state_cases() -> list[dict]:
    cases = []
    for index, (name, msg) in enumerate(messages()):
        iv = bytes([0xA0 + index]) * 16
        version = StateVersion(wall_ms=1796400000123 + index, counter=index, author="phone")
        body = fernet_token(encode_frame(msg), iv)
        frame = encode_state_frame("clipboard", version, body.encode("ascii"))
        cases.append(
            {
                "name": name,
                "key": "clipboard",
                "author": version.author,
                "wall_ms": version.wall_ms,
                "counter": version.counter,
                "fernet_key": TEST_KEY,
                "nonce_hex": iv.hex(),
                "timestamp": TIMESTAMP,
                "frame_b64": b64(frame),
            }
        )
    return cases


def image_blob_cases() -> list[dict]:
    """A real image through the whole chain, laptop -> phone: payload, plaintext
    frame, Fernet with a fixed IV, state frame. The Kotlin test decrypts and checks
    the pixels' header; it also re-encrypts and must get the same token."""
    cases = []
    for index, (width, height) in enumerate([(48, 32)]):
        data = stored_png(width, height)
        msg = ClipMessage(
            origin="laptop",
            seq=1796400001000 + index,
            payload=image_payload(data, "image/png"),
            msg_id=f"{0xB10B0000 + index:032x}",
            created_at=1796400001.25,
        )
        plaintext = encode_frame(msg)
        iv = bytes([0xC0 + index]) * 16
        token = fernet_token(plaintext, iv)
        version = StateVersion(wall_ms=1796400001000 + index, counter=0, author="laptop")
        frame = encode_state_frame("clipboard", version, token.encode("ascii"))
        cases.append(
            {
                "name": f"png_{width}x{height}",
                "mime": "image/png",
                "width": width,
                "height": height,
                "body_b64": b64(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "content_hash": msg.content_hash,
                "origin": msg.origin,
                "seq": msg.seq,
                "msg_id": msg.msg_id,
                "frame_b64": b64(plaintext),
                "fernet_key": TEST_KEY,
                "nonce_hex": iv.hex(),
                "timestamp": TIMESTAMP,
                "token": token,
                "author": version.author,
                "wall_ms": version.wall_ms,
                "counter": version.counter,
                "state_frame_b64": b64(frame),
            }
        )
    return cases


def beacon_case() -> dict:
    ts = 1796400000.123456
    datagram = encode_beacon(
        group="family-a", device_id="laptop", port=48767, ts=ts, token=TEST_TOKEN
    )
    return {
        "token": TEST_TOKEN,
        "group": "family-a",
        "device_id": "laptop",
        "port": 48767,
        "datagram": datagram.decode("utf-8"),
    }


def build() -> dict:
    versions = [
        StateVersion(5, 0, "b"),
        StateVersion(4, 9, "z"),
        StateVersion(5, 1, "a"),
        StateVersion(5, 0, "a"),
        StateVersion(5, 0, "Z"),
    ]
    return {
        "format": "clipsync-wire-vectors",
        "version": 1,
        "warning": "TEST-ONLY keys and tokens. Public. Never use them for a real group.",
        "fernet": fernet_cases(),
        "messages": message_cases(),
        "state_frames": state_cases(),
        "image_blobs": image_blob_cases(),
        "control": {
            "hello_default_group": encode_hello_message(
                Hello(device_id="phone", name="Phone", will_hub=False)
            ),
            "hello_named_group": encode_hello_message(
                Hello(device_id="phone", name="Phone", will_hub=False, group_id="family-a")
            ),
            "state_sync": encode_state_sync(),
            "leaving": encode_leaving(),
        },
        "versions_ascending": [
            [v.wall_ms, v.counter, v.author] for v in sorted(versions)
        ],
        "beacon": beacon_case(),
        "library": library_cases(),
    }


def library_cases() -> dict:
    """Plan Part 1a (2026-12-31): delivery acks in both versions and an event frame."""
    from meshcore.delivery import (
        encode_ack_ready,
        encode_ack_sub,
        encode_item_ack,
        encode_item_held,
    )
    from meshcore.messages import CHANNEL_EVENT

    item = StateVersion(1796400000123, 4, "laptop")
    event = encode_state_frame(
        "notes", StateVersion(1796400000999, 0, "phone"), b"opaque-body",
        to=["laptop"], channel=CHANNEL_EVENT, ttl=600,
    )
    return {
        "ack_sub_v1": encode_ack_sub(1),
        "ack_sub_v2": encode_ack_sub(2),
        "ack_ready_v1": encode_ack_ready(1),
        "ack_ready_v2": encode_ack_ready(2),
        "held_v1": encode_item_held(item, ["phone", "tablet"], v=1),
        "held_v2": encode_item_held(item, ["phone", "tablet"], v=2),
        "ack_v1_from_member": encode_item_ack(item, v=1),
        "ack_v2_from_member": encode_item_ack(item, v=2),
        "ack_v2_from_hub": encode_item_ack(item, "phone", v=2),
        "event_frame_b64": b64(event),
    }


def render() -> str:
    return json.dumps(build(), indent=2, ensure_ascii=True) + "\n"


def main(argv: list[str]) -> int:
    text = render()
    if "--check" in argv:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
        if current != text:
            sys.stderr.write(f"{OUTPUT} is out of date\n")
            return 1
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(text, encoding="utf-8")
    sys.stdout.write(f"wrote {OUTPUT}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
