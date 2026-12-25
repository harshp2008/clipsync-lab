"""The "tablet" device kind (B51): on the wire and on disk it is a phone with a subkind,
so a peer that predates tablets still shows a phone.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clipsync.config import ConfigError, load_config
from meshcore.messages import Hello, decode_hello, encode_hello_message
from meshcore.status import KnownDevices, decode_status, encode_status_roster, encode_status_sub

# What the Android app sends (android DeliveryTest has the same string).
APP_HELLO = (
    '{"device_id":"tab","group_id":"g","kind":"phone","name":"Tablet",'
    '"subkind":"tablet","type":"hello","will_hub":false}'
)


def test_the_hello_of_a_tablet_both_ways() -> None:
    sent = encode_hello_message(Hello("tab", "Tablet", will_hub=False, group_id="g", kind="tablet"))
    assert json.loads(sent) == json.loads(APP_HELLO)
    assert decode_hello(json.loads(APP_HELLO)).kind == "tablet"
    # An older reader takes "kind" alone, which says phone.
    assert json.loads(APP_HELLO)["kind"] == "phone"


def test_unknown_subkinds_are_ignored() -> None:
    base = {"device_id": "a", "name": "A"}
    assert decode_hello({**base, "kind": "phone", "subkind": "watch"}).kind == "phone"
    assert decode_hello({**base, "kind": "laptop", "subkind": "tablet"}).kind == "laptop"


def test_the_roster_keeps_it_on_disk_and_on_the_wire(tmp_path: Path) -> None:
    known = KnownDevices(tmp_path / "known.json")
    known.observe("tab", "Tablet", "tablet")
    assert known.view(["tab"])[0]["kind"] == "tablet"
    assert KnownDevices(tmp_path / "known.json").view([])[0]["kind"] == "tablet"

    (entry,) = known.to_json()
    assert (entry["kind"], entry["subkind"]) == ("phone", "tablet")
    assert json.loads(encode_status_sub(known.to_json()))["known"][0]["subkind"] == "tablet"

    wire = encode_status_roster(you="tab", hub=None, devices=known.view(["tab"]), now_ms=1)
    (device,) = json.loads(wire)["devices"]
    assert (device["kind"], device["subkind"]) == ("phone", "tablet")
    assert decode_status("status_roster", json.loads(wire))["devices"][0]["kind"] == "tablet"


def test_a_device_first_guessed_as_a_phone_becomes_a_tablet(tmp_path: Path) -> None:
    known = KnownDevices()
    known.observe("phone", "Tablet")  # the old app: no kind
    assert known.view([])[0]["kind"] == "phone"
    assert known.observe("phone", "Tablet", "tablet") is True
    assert known.view([])[0]["kind"] == "tablet"


def test_the_config_file_accepts_it(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    base = f'device_id = "t"\ntoken = "{"x" * 32}"\nrelay = {{address = "127.0.0.1:1"}}\n'
    path.write_text(base + 'kind = "tablet"\n')
    assert load_config(path).kind == "tablet"
    path.write_text(base + 'kind = "toaster"\n')
    with pytest.raises(ConfigError):
        load_config(path)
