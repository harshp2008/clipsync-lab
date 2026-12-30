"""Tests behind claims in docs/security.md that no other test covered (build plan 0b)."""

from __future__ import annotations

import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from clipsync.clipboard import FakeClipboard
from clipsync.config import ConfigError, load_config
from clipsync.crypto import FernetCodec
from clipsync.engine import SyncEngine
from clipsync.protocol import text_payload
from clipsync.transport import make_pair
from meshcore.coordination import StateVersion
from meshcore.hub import HubServer
from meshcore.link import Link, relay_url
from meshcore.messages import Hello, encode_state_frame, encode_state_sync

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "claims-token-7f3a9c1e5b2d8f4a6c0e"


def wait_until(predicate, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


# -- the hub ------------------------------------------------------------------


def test_a_hub_config_with_an_e2e_key_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "relay.toml"
    path.write_text(
        'device_id = "box"\nrole = "relay"\n'
        f'token = "unused"\ne2e_key = "{Fernet.generate_key().decode()}"\n'
        f'[[serve_groups]]\nid = "g"\ntoken = "{TOKEN}"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="must not have an 'e2e_key'"):
        load_config(path)


def test_the_hub_drops_a_clip_sent_under_another_device_id() -> None:
    with HubServer(token=TOKEN, host="127.0.0.1", port=0) as hub:
        got: list[bytes] = []
        url = relay_url(hub.port)
        sender = Link(url, TOKEN, hello=Hello(device_id="phone", name="Phone"), reconnect=False)
        receiver = Link(
            url,
            TOKEN,
            hello=Hello(device_id="laptop", name="Laptop"),
            reconnect=False,
            on_payload=lambda _sender, payload: got.append(payload),
        )
        try:
            receiver.connect()
            receiver.send_control(encode_state_sync())
            sender.connect()
            assert wait_until(lambda: {h.device_id for h in receiver.roster} >= {"phone", "laptop"})
            now = int(time.time() * 1000)
            forged = encode_state_frame("clipboard", StateVersion(now, 0, "tablet"), b"forged")
            honest = encode_state_frame("clipboard", StateVersion(now, 1, "phone"), b"honest")
            sender.send(forged)
            sender.send(honest)  # in order on one connection, so the forged one was seen first
            assert wait_until(lambda: honest in got)
            assert forged not in got
        finally:
            sender.close()
            receiver.close()


# -- replay -------------------------------------------------------------------


def test_a_replayed_clip_is_ignored_only_until_the_receiver_restarts() -> None:
    """The limit too: docs/security.md says a restarted receiver accepts an old frame."""
    codec = FernetCodec.generate()
    sent_a, sent_b = make_pair()
    phone = SyncEngine("phone", FakeClipboard(), sent_a, codec=codec)
    phone_clip = phone._clipboard
    frames: list[bytes] = []
    for text in ("old secret", "new text"):
        phone_clip.set_payload(text_payload(text))
        phone.poll_once()
        frames += sent_b.recv()

    wire_in, wire_out = make_pair()
    clip = FakeClipboard()
    laptop = SyncEngine("laptop", clip, wire_out, codec=codec)
    for frame in (*frames, frames[0]):
        wire_in.send(frame)
        laptop.poll_once()
    assert [write.text for write in clip.writes] == ["old secret", "new text"]

    restarted_clip = FakeClipboard()
    restarted = SyncEngine("laptop", restarted_clip, wire_out, codec=codec)
    wire_in.send(frames[0])
    restarted.poll_once()
    assert [write.text for write in restarted_clip.writes] == ["old secret"]


# -- Android manifests ---------------------------------------------------------

ANDROID = "{http://schemas.android.com/apk/res/android}"


def components(manifest: str) -> list[ET.Element]:
    application = ET.parse(ROOT / "android/app/src" / manifest).getroot().find("application")
    assert application is not None
    return [e for e in application if e.tag in ("activity", "service", "receiver", "provider")]


def test_the_app_has_no_cloud_backup() -> None:
    application = ET.parse(ROOT / "android/app/src/main/AndroidManifest.xml").getroot().find("application")
    assert application is not None
    assert application.get(ANDROID + "allowBackup") == "false"


def test_every_component_another_app_can_reach_asks_for_a_permission() -> None:
    exported = {
        e.get(ANDROID + "name"): e.get(ANDROID + "permission")
        for e in components("main/AndroidManifest.xml")
        if e.get(ANDROID + "exported") == "true"
    }
    assert exported == {
        ".MainActivity": None,  # the launcher icon
        ".SendTileService": "android.permission.BIND_QUICK_SETTINGS_TILE",
        ".PasteTileService": "android.permission.BIND_QUICK_SETTINGS_TILE",
        ".embedded.HelperProvider": "android.permission.INTERACT_ACROSS_USERS_FULL",
        "rikka.shizuku.ShizukuProvider": "android.permission.INTERACT_ACROSS_USERS_FULL",
    }


def test_debug_screens_answer_only_adb() -> None:
    """DUMP is held by the adb shell, never by an ordinary app."""
    debug = components("debug/AndroidManifest.xml")
    assert debug
    for element in debug:
        assert element.get(ANDROID + "permission") == "android.permission.DUMP", element.get(ANDROID + "name")
    assert not any("Debug" in e.get(ANDROID + "name", "") for e in components("main/AndroidManifest.xml"))


# -- the box installer ---------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "why"),
    [
        ('bind = "0.0.0.0"\n', "cleartext"),
        ('bind = "100.64.0.1"\ne2e_key = "x"\n', "must not contain an e2e_key"),
    ],
)
def test_the_box_installer_refuses_a_hub_on_every_address_or_with_a_key(
    tmp_path: Path, line: str, why: str
) -> None:
    """A dry run that stops at the first checks: it changes nothing and needs no root."""
    # The installer only asks that the bundle files exist before it reads the config.
    for name in ("clipsync/daemon.py", "meshcore/node.py", "clipsync-relay.service",
                 "wait_for_address.py", "nft_rule.py"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("", encoding="utf-8")
    shutil.copy(ROOT / "deploy/box/install.sh", tmp_path / "install.sh")
    (tmp_path / "relay.toml").write_text(line + "port = 48765\n", encoding="utf-8")

    done = subprocess.run(
        ["bash", str(tmp_path / "install.sh")], capture_output=True, text=True, timeout=30
    )

    assert done.returncode == 1
    assert why in done.stderr
