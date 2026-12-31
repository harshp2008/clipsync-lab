#!/usr/bin/env python3
"""Writes tests/vectors/meshcore_join_v1.json: one join and one device list, with every value the
two implementations (meshcore/ and android/.../mesh/) must agree on.

The keys, token and code in it are made for the file and used nowhere else. The file is made
anew on each run (new keys); tests/test_join_vectors.py checks it against meshcore.

    PYTHONPATH=. python3 scripts/gen_join_vectors.py
"""

from __future__ import annotations

import json
from pathlib import Path

from meshcore.crypto import PrivateKey, new_group_key
from meshcore.members import Identity, MemberLog, group_challenge, key_proof
from meshcore.membership import _hello_text
from meshcore.pairing import Approver, Joiner, make_info, new_room, parse_info

OUT = Path(__file__).resolve().parents[1] / "tests" / "vectors" / "meshcore_join_v1.json"
GROUP, CODE, ROUNDS = "vector-group", "ABCDEFGH", 600_000


def key(private: PrivateKey) -> str:
    return private.dump() + "." + private.public


def record(name: str, identity: Identity) -> str:
    return make_info(device_id=name, name=f"{name.title()} é", kind="laptop", role="device",
                     sign=identity.sign.public, box=identity.box.public)


def main() -> None:
    a, b, c = (Identity(PrivateKey(), PrivateKey()) for _ in range(3))
    token, e2e = "vector-token-1", new_group_key()
    token2, e2e2 = "vector-token-2", new_group_key()

    log = MemberLog(GROUP)
    log.append(log.make_create(a, parse_info(record("a", a)), token, e2e))
    log.append(log.make_add(a, "a", parse_info(record("b", b))))
    log.append(log.make_add(b, "b", parse_info(record("c", c))))
    before = list(log.entries)
    log.append(log.make_remove(a, "a", "c", token2, e2e2))

    info = record("b", b)
    once_j, once_a = PrivateKey(), PrivateKey()
    joiner = Joiner(info, b.sign, code=CODE, room=new_room(), key=once_j)
    approver = Approver(joiner.open_message(), CODE, key=once_a)
    accept = approver.accept_message()
    confirm = joiner.on_accept(accept)
    approver.on_confirm(confirm)
    grant = {
        "v": 1, "group": GROUP, "token": token, "e2e_key": e2e, "device_id": "b", "by": "a", "via": "self",
        "relay": {"address": "ws://100.64.0.1:48765/", "device_id": "box"},
        "peers": [
            {"device_id": "a", "name": "A", "address": "100.64.0.2:48765", "will_hub": True,
             "addresses": [{"kind": "lan", "host": "192.168.1.2"}]},
            {"device_id": "d", "name": "D", "address": "100.64.0.3:48765", "will_hub": False,
             "addresses": []},
        ],
        "log": before,
    }
    sealed = approver.grant_message(grant)
    nonce = "00" * 32
    OUT.write_text(json.dumps({
        "about": "Made by scripts/gen_join_vectors.py. Throwaway keys, used nowhere else.",
        "join": {
            "code": CODE, "room": joiner.room, "rounds": ROUNDS, "info": info,
            "joiner_key": key(once_j), "sign_key": key(b.sign),
            "accept": accept, "confirm_mac": confirm["mac"], "grant": sealed,
            "done": joiner.done_message(), "wrong_accept": Approver(
                joiner.open_message(), "HGFEDCBA", key=once_a).accept_message(),
        },
        "list": {
            "group": GROUP, "token": token, "e2e_key": e2e, "token2": token2, "e2e_key2": e2e2,
            "entries": log.entries, "hashes": log.hashes,
            "b": {"sign": key(b.sign), "box": key(b.box)}, "c": {"sign": key(c.sign), "box": key(c.box)},
            "hello": {"info": info, "head": log.head,
                      "proof": key_proof(e2e2, GROUP, _hello_text(info, log.head))},
            "challenge": {"nonce": nonce, "sig": b.sign.sign(group_challenge(GROUP, nonce))},
        },
    }, indent=1, ensure_ascii=True) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
