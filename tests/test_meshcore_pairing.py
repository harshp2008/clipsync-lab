"""The code-based join exchange (meshcore.pairing) and the new crypto helpers."""

from __future__ import annotations

import json

import pytest

from meshcore.crypto import (
    MeshCryptoError,
    PrivateKey,
    seal_for,
    unseal_for,
    verify_signature,
)
from meshcore import pairing
from meshcore.pairing import (
    MAX_WRONG_CODES,
    Approver,
    Joiner,
    PairingError,
    WrongCode,
    make_info,
    normalize_code,
)

REAL_ROUNDS = pairing.PBKDF2_ROUNDS  # read before any fixture patches it
GRANT = {"group": "g1", "token": "secret-token-value", "e2e_key": "secret-key-value"}


@pytest.fixture(autouse=True)
def fast_pbkdf2(monkeypatch):
    # The real 600 000 rounds are covered by test_rounds_are_600k; here speed matters.
    monkeypatch.setattr(pairing, "PBKDF2_ROUNDS", 1000)


def _joiner(clock=None, **kw):
    ident = PrivateKey()
    info = make_info(
        device_id="old-laptop", name="Old laptop", kind="laptop", role="device",
        sign=ident.public, box=PrivateKey().public,
    )
    args = {"clock": clock} if clock is not None else {}
    return Joiner(info, ident, **args, **kw)


def _run(joiner: Joiner, code: str):
    approver = Approver(joiner.open_message(), code)
    confirm = joiner.on_accept(approver.accept_message())
    approver.on_confirm(confirm)
    grant = joiner.on_grant(approver.grant_message(GRANT))
    approver.on_done(joiner.done_message())
    return approver, grant


def test_rounds_are_600k():
    assert REAL_ROUNDS == 600_000


def test_join_with_the_right_code():
    joiner = _joiner()
    approver, grant = _run(joiner, joiner.code.lower())
    assert grant == GRANT
    assert approver.record["id"] == "old-laptop"
    assert joiner.spent


def test_code_can_be_typed_with_a_dash_and_spaces():
    joiner = _joiner()
    _approver, grant = _run(joiner, " " + pairing.format_code(joiner.code) + " ")
    assert grant == GRANT


def test_wrong_code_is_refused_by_the_joiner_and_counted():
    joiner = _joiner()
    wrong = "ABCDEFGH" if joiner.code != "ABCDEFGH" else "HGFEDCBA"
    for left in range(MAX_WRONG_CODES - 1, -1, -1):
        approver = Approver(joiner.open_message(), wrong)
        with pytest.raises(WrongCode) as exc:
            joiner.on_accept(approver.accept_message())
        assert exc.value.left == left
    # Burnt: even the right code is refused now.
    approver = Approver(joiner.open_message(), joiner.code)
    with pytest.raises(PairingError, match="used up"):
        joiner.on_accept(approver.accept_message())


def test_reject_reaches_the_approver_as_wrong_code():
    joiner = _joiner()
    approver = Approver(joiner.open_message(), "ABCDEFGH" if joiner.code != "ABCDEFGH" else "HGFEDCBA")
    with pytest.raises(WrongCode):
        joiner.on_accept(approver.accept_message())
    with pytest.raises(WrongCode) as exc:
        approver.on_confirm(joiner.reject_message())
    assert exc.value.left == MAX_WRONG_CODES - 1


def test_a_code_is_single_use():
    joiner = _joiner()
    _run(joiner, joiner.code)
    approver = Approver(joiner.open_message(), joiner.code)
    with pytest.raises(PairingError, match="used up"):
        joiner.on_accept(approver.accept_message())


def test_a_replayed_accept_does_not_fit_another_room():
    # Someone who saw a whole earlier exchange (and even its code) replays the accept
    # against a new request: the transcript names the room and both one-time keys.
    first = _joiner()
    old_accept = Approver(first.open_message(), first.code).accept_message()
    second = _joiner(code=first.code)
    with pytest.raises(WrongCode):
        second.on_accept(old_accept)


def test_a_stolen_code_with_a_swapped_key_fails_the_qr_check():
    joiner = _joiner()
    attacker = _joiner(code=joiner.code)  # knows the code, sends its own request
    with pytest.raises(PairingError, match="QR"):
        Approver(attacker.open_message(), joiner.code, expect_fingerprint=pairing.fingerprint(joiner.public))
    Approver(joiner.open_message(), joiner.code, expect_fingerprint=pairing.fingerprint(joiner.public))


def test_the_code_expires(monkeypatch):
    now = [1000.0]
    joiner = _joiner(clock=lambda: now[0])
    now[0] += pairing.CODE_LIFETIME_S + 1
    approver = Approver(joiner.open_message(), joiner.code)
    with pytest.raises(PairingError, match="expired"):
        joiner.on_accept(approver.accept_message())


def test_the_approver_needs_the_identity_signature():
    joiner = _joiner()
    approver = Approver(joiner.open_message(), joiner.code)
    confirm = joiner.on_accept(approver.accept_message())
    confirm["sig"] = PrivateKey().sign(b"something else")
    with pytest.raises(PairingError, match="does not hold"):
        approver.on_confirm(confirm)
    with pytest.raises(PairingError, match="not proved"):
        approver.grant_message(GRANT)


def test_a_tampered_grant_does_not_open():
    joiner = _joiner()
    approver = Approver(joiner.open_message(), joiner.code)
    approver.on_confirm(joiner.on_accept(approver.accept_message()))
    message = approver.grant_message(GRANT)
    box = message["box"]
    message["box"] = box[:-4] + ("AAAA" if box[-4:] != "AAAA" else "BBBB")
    with pytest.raises(PairingError, match="did not open"):
        joiner.on_grant(message)


def test_a_changed_info_changes_the_transcript():
    joiner = _joiner()
    request = joiner.open_message()
    record = json.loads(request["info"])
    record["name"] = "Evil laptop"
    request["info"] = json.dumps(record, sort_keys=True, separators=(",", ":"))
    approver = Approver(request, joiner.code)
    with pytest.raises(WrongCode):
        joiner.on_accept(approver.accept_message())


def test_no_secret_in_any_message_or_repr():
    joiner = _joiner()
    approver = Approver(joiner.open_message(), joiner.code)
    messages = [joiner.open_message(), approver.accept_message()]
    messages.append(joiner.on_accept(messages[-1]))
    approver.on_confirm(messages[-1])
    messages.append(approver.grant_message(GRANT))
    joiner.on_grant(messages[-1])
    messages.append(joiner.done_message())
    wire = json.dumps(messages)
    for secret in (joiner.code, GRANT["token"], GRANT["e2e_key"]):
        assert secret not in wire
    for obj in (joiner, approver, PrivateKey()):
        assert "(...)" in repr(obj)


@pytest.mark.parametrize("text", ["", "ABC", "ABCDEFG0", "ABCDEFGHI", "ABCD EFGI"])
def test_bad_codes_are_refused(text):
    with pytest.raises(PairingError):
        normalize_code(text)


def test_invalid_requests_are_refused():
    joiner = _joiner()
    good = joiner.open_message()
    for field, value in (("alg", "spake2"), ("room", "../x"), ("pk", "AAAA"), ("info", "{}")):
        bad = dict(good, **{field: value})
        with pytest.raises(PairingError):
            Approver(bad, joiner.code)


def test_info_rejects_bad_ids_and_addresses():
    key = PrivateKey().public
    with pytest.raises(PairingError):
        make_info(device_id="Bad Id", name="x", kind="laptop", role="device", sign=key, box=key)
    with pytest.raises(PairingError):
        make_info(device_id="ok", name="x", kind="laptop", role="device", sign=key, box=key,
                  addrs=["a b"])
    with pytest.raises(PairingError):
        make_info(device_id="ok", name="x", kind="laptop", role="boss", sign=key, box=key)
    record = pairing.parse_info(
        make_info(device_id="ok", name="line\nbreak\x1b[31m", kind="toaster", role="device",
                  sign=key, box=key)
    )
    assert record["kind"] == "other"
    assert "\n" not in record["name"] and "\x1b" not in record["name"]


def test_pair_uri_round_trip():
    joiner = _joiner()
    uri = pairing.pair_uri(joiner, "100.78.225.111:48765")
    parsed = pairing.parse_pair_uri(uri)
    assert parsed == {
        "code": joiner.code, "room": joiner.room,
        "fingerprint": pairing.fingerprint(joiner.public), "hub": "100.78.225.111:48765",
    }
    with pytest.raises(PairingError):
        pairing.parse_pair_uri("https://pair?c=x")


def test_clean_device_id():
    assert pairing.clean_device_id("Harsh's Old-Laptop!") == "harsh-s-old-laptop"
    assert pairing.clean_device_id("***") == "device"


# -- crypto helpers ---------------------------------------------------------------------


def test_private_key_round_trip_and_signature():
    key = PrivateKey()
    again = PrivateKey.load(key.dump())
    assert again.public == key.public
    sig = key.sign(b"data")
    assert verify_signature(key.public, sig, b"data")
    assert not verify_signature(key.public, sig, b"other")
    assert not verify_signature(PrivateKey().public, sig, b"data")
    assert not verify_signature(key.public, "!!", b"data")
    with pytest.raises(MeshCryptoError):
        PrivateKey.load("bm90IGEga2V5")


def test_seal_for_only_opens_for_its_key():
    box_key = PrivateKey()
    sealed = seal_for(box_key.public, b"group secrets", b"aad")
    assert unseal_for(box_key, sealed, b"aad") == b"group secrets"
    with pytest.raises(MeshCryptoError):
        unseal_for(PrivateKey(), sealed, b"aad")
    with pytest.raises(MeshCryptoError):
        unseal_for(box_key, sealed, b"other aad")
