"""meshcore agrees with tests/vectors/meshcore_join_v1.json, which the Android tests read too."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from meshcore.crypto import PrivateKey, verify_signature
from meshcore.members import MemberLog, group_challenge, key_proof
from meshcore.membership import _hello_text
from meshcore.pairing import Joiner, WrongCode

V = json.loads((Path(__file__).parent / "vectors" / "meshcore_join_v1.json").read_text())


def key(text: str) -> PrivateKey:
    private = PrivateKey.load(text.split(".")[0])
    assert private.public == text.split(".")[1]
    return private


def test_the_joiners_side():
    v = V["join"]
    joiner = Joiner(v["info"], key(v["sign_key"]), code=v["code"], room=v["room"], key=key(v["joiner_key"]))
    with pytest.raises(WrongCode):
        joiner.on_accept(v["wrong_accept"])
    assert joiner.on_accept(v["accept"])["mac"] == v["confirm_mac"]
    grant = joiner.on_grant(v["grant"])
    assert joiner.done_message() == v["done"]
    assert (grant["token"], grant["e2e_key"]) == (V["list"]["token"], V["list"]["e2e_key"])


def test_the_device_list():
    v = V["list"]
    log = MemberLog(v["group"])
    for entry in v["entries"]:
        log.append(entry)
    assert log.hashes == v["hashes"] and list(log.devices) == ["a", "b"]
    assert log.created_with(v["e2e_key"])
    assert log.secrets_for("b", key(v["b"]["box"])) == (v["token2"], v["e2e_key2"])
    assert log.removal_of(key(v["c"]["sign"]).public) == 4
    hello = v["hello"]
    assert key_proof(v["e2e_key2"], v["group"], _hello_text(hello["info"], hello["head"])) == hello["proof"]
    challenge = v["challenge"]
    assert verify_signature(
        key(v["b"]["sign"]).public, challenge["sig"], group_challenge(v["group"], challenge["nonce"])
    )
