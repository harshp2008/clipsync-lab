"""clipsync join / approve / setup / doctor (clipsync/setup.py)."""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

import pytest

from clipsync import setup as cs_setup
from clipsync.config import load_config
from clipsync.control import ControlServer
from meshcore import pairing
from meshcore.config import MeshConfig
from meshcore.node import Node
from tests.ports import free_port

KEY = "UvgSaNLtITW5BN3E5_vIkyLn5hPCuX6iZjxVJpDlKr8="
TOKEN = "setup-test-token-0123456789abcdef"


@pytest.fixture(autouse=True)
def fast_pbkdf2(monkeypatch):
    monkeypatch.setattr(pairing, "PBKDF2_ROUNDS", 1000)


def wait_for(check, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


@pytest.fixture
def approver(tmp_path):
    node = Node(MeshConfig(
        device_id="laptop", name="Laptop", token=TOKEN, group_id="fam", e2e_key=KEY,
        bind="127.0.0.1", port=free_port(), state_dir=str(tmp_path / "a"), debounce=0.0,
    ))
    node.enable_pairing()
    node.start()
    wait_for(lambda: node.is_hub)
    yield node
    node.stop()


class Run:
    def __init__(self, argv):
        self.lines: list[str] = []
        self.code = None
        self.thread = threading.Thread(target=self._go, args=(argv,), daemon=True)
        self.thread.start()

    def _go(self, argv):
        self.code = cs_setup.run_setup(argv, say=self.lines.append)

    def shown_code(self):
        for line in self.lines:
            found = re.search(r"Code: ([A-Z0-9]{4}-[A-Z0-9]{4})", line)
            if found:
                return found.group(1)
        return None

    def wait(self, timeout=20):
        self.thread.join(timeout)
        assert not self.thread.is_alive()
        return self.code


def join_args(tmp_path, approver, *extra):
    return ["join", "--hub", f"127.0.0.1:{approver._config.port}", "--config",
            str(tmp_path / "cfg" / "config.toml"), "--state-dir", str(tmp_path / "state"),
            "--no-service", "--no-tailscale", "--id", "old-laptop", "--port", str(free_port()),
            *extra]


def test_join_writes_a_working_config_and_never_prints_a_secret(tmp_path, approver):
    run = Run(join_args(tmp_path, approver))
    code = wait_for(run.shown_code)
    room = wait_for(approver.pair_requests)[0]["room"]
    approver.approve_join(room, code)
    assert run.wait() == 0, run.lines
    config = tmp_path / "cfg" / "config.toml"
    cfg = load_config(config)
    assert (cfg.device_id, cfg.group_id, cfg.token, cfg.e2e_key) == ("old-laptop", "fam", TOKEN, KEY)
    assert cfg.uses_meshcore() and cfg.will_hub is False and cfg.bind == "127.0.0.1"
    for path in config.parent.iterdir():
        assert path.stat().st_mode & 0o777 == 0o600, path
    assert TOKEN not in config.read_text() and KEY not in config.read_text()
    output = "\n".join(run.lines)
    assert TOKEN not in output and KEY not in output
    identity = tmp_path / "state" / "identity.json"
    assert identity.stat().st_mode & 0o777 == 0o600


def test_join_again_does_nothing(tmp_path, approver):
    config = tmp_path / "cfg" / "config.toml"
    config.parent.mkdir()
    config.write_text(f'device_id = "x"\ntoken = "t"\nmesh = true\n')
    lines: list[str] = []
    assert cs_setup.run_setup(join_args(tmp_path, approver), say=lines.append) == 0
    assert "set up already" in lines[0]
    assert not approver.pair_requests()


def test_dry_run_writes_nothing(tmp_path, approver):
    lines: list[str] = []
    args = join_args(tmp_path, approver, "--dry-run")
    args.remove("--no-service")
    assert cs_setup.run_setup(args, say=lines.append) == 0
    assert not (tmp_path / "cfg").exists() and not (tmp_path / "state").exists()
    assert any("would install" in line for line in lines)
    assert not approver.pair_requests()


def test_approve_through_the_control_socket(tmp_path, approver):
    from clipsync.daemon import ClipboardDaemon

    class Holder:
        node = approver
        connected = True

    handle = ClipboardDaemon._control_pair
    sock = tmp_path / "c.sock"

    def handler(line):
        words = line.split()
        return handle(type("D", (), {"_transport": Holder})(), words[1:])

    server = ControlServer(sock, handler)
    server.start()
    try:
        run = Run(join_args(tmp_path, approver))
        code = wait_for(run.shown_code)
        wait_for(approver.pair_requests)
        lines: list[str] = []
        assert cs_setup.run_setup(["approve", code, "--socket", str(sock)], say=lines.append) == 0, lines
        assert "joined the group as 'old-laptop'" in lines[-1]
        assert code not in "\n".join(lines)
        assert run.wait() == 0
    finally:
        server.close()


def test_approve_with_a_wrong_code_then_nothing_waits(tmp_path, approver):
    from clipsync.daemon import ClipboardDaemon

    class Holder:
        node = approver

    def handler(line):
        return ClipboardDaemon._control_pair(type("D", (), {"_transport": Holder})(), line.split()[1:])

    sock = tmp_path / "c.sock"
    server = ControlServer(sock, handler)
    server.start()
    try:
        lines: list[str] = []
        assert cs_setup.run_setup(["approve", "ABCD-EFGH", "--socket", str(sock)], say=lines.append) == 1
        assert "No device is waiting" in lines[-1]
        run = Run(join_args(tmp_path, approver))
        code = wait_for(run.shown_code)
        wait_for(approver.pair_requests)
        wrong = "ABCD-EFGH" if code != "ABCD-EFGH" else "HGFE-DCBA"
        lines = []
        assert cs_setup.run_setup(["approve", wrong, "--socket", str(sock)], say=lines.append) == 1
        assert "wrong code" in lines[-1]
        assert cs_setup.run_setup(["approve", code, "--socket", str(sock)], say=lines.append) == 0
        assert run.wait() == 0
    finally:
        server.close()


def test_devices_revoke_and_join_again(tmp_path, approver):
    from clipsync.daemon import ClipboardDaemon

    def serve(node, name):
        holder = type("T", (), {"node": node})
        fake = type("D", (), {"_transport": holder})()
        server = ControlServer(
            tmp_path / name, lambda line: ClipboardDaemon._control_group(fake, line.split()[1:])
        )
        server.start()
        return server, ["--socket", str(tmp_path / name)]

    def command(*argv):
        lines: list[str] = []
        return cs_setup.run_setup(list(argv), say=lines.append), "\n".join(lines)

    server, sock = serve(approver, "a.sock")
    joined = None
    servers = [server]
    try:
        run = Run(join_args(tmp_path, approver))
        code = wait_for(run.shown_code)
        approver.approve_join(wait_for(approver.pair_requests)[0]["room"], code)
        assert run.wait() == 0
        joined = Node(load_config(tmp_path / "cfg" / "config.toml").to_mesh_config())
        joined.enable_pairing()
        joined.start()
        wait_for(lambda: joined.connected and "old-laptop" in joined._log.devices)
        wait_for(lambda: "old-laptop" in [d["id"] for d in approver.list_devices() if d["online"]])

        status, text = command("devices", *sock)
        assert status == 0 and "old-laptop" in text and "this device" in text
        assert command("revoke", "nobody", "--yes", *sock)[0] == cs_setup.EXIT_USAGE
        status, text = command("revoke", "old-laptop", *sock)
        assert status != 0 and "old-laptop" in approver._log.devices  # nobody said yes
        status, text = command("revoke", "old-laptop", "--yes", *sock)
        assert status == 0, text
        wait_for(lambda: joined.removed)
        server, joined_sock = serve(joined, "b.sock")
        servers.append(server)
        assert "clipsync join --again" in command("devices", *joined_sock)[1]
        wait_for(lambda: approver._config.token != TOKEN and approver.is_hub)

        run = Run(join_args(tmp_path, approver, "--again"))
        code = wait_for(run.shown_code)
        approver.approve_join(wait_for(approver.pair_requests)[0]["room"], code)
        assert run.wait() == 0, run.lines
        cfg = load_config(tmp_path / "cfg" / "config.toml")
        assert cfg.device_id == "old-laptop"  # the same key, so the same id
        assert cfg.token == approver._config.token and cfg.e2e_key == approver._config.e2e_key
        assert len(list((tmp_path / "cfg").glob("*.old-*"))) == 3
        joined.stop()
        joined = Node(cfg.to_mesh_config())
        joined.enable_pairing()
        joined.start()
        wait_for(lambda: joined.connected and joined.hub_id == "laptop" and not joined.removed)
    finally:
        for server in servers:
            server.close()
        if joined is not None:
            joined.stop()


def test_setup_new_group_then_doctor(tmp_path, monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    config = tmp_path / "cfg" / "config.toml"
    lines: list[str] = []
    common = ["--config", str(config), "--state-dir", str(tmp_path / "s"), "--bind", "127.0.0.1"]
    assert cs_setup.run_setup(["setup", "--dry-run", "--new-group", "Home", *common], say=lines.append) == 0
    assert not config.exists()
    assert cs_setup.run_setup(["setup", "--new-group", "Home", *common], say=lines.append) == 0
    cfg = load_config(config)
    assert cfg.group_id == "home" and cfg.uses_meshcore() and cfg.will_hub
    output = "\n".join(lines)
    assert cfg.token not in output and cfg.e2e_key not in output
    # Idempotent.
    assert cs_setup.run_setup(["setup", "--new-group", "Home", *common], say=lines.append) == 0
    assert "set up already" in lines[-1]
    # Doctor: no daemon, and a config made readable by others.
    config.chmod(0o644)
    found = cs_setup.doctor_checks(config, tmp_path / "none.sock", "x.service")
    problems = " ".join(f["problem"] for f in found)
    assert "readable by others" in problems and "daemon is not answering" in problems
    assert all(f["fix"] for f in found)
    assert cfg.token not in json.dumps(found)
    lines = []
    assert cs_setup.run_setup(["doctor", "--config", str(config), "--socket", str(tmp_path / "none.sock"),
                               "--json"], say=lines.append) == 1
    assert json.loads(lines[0])["ok"] is False


def test_doctor_without_a_config(tmp_path):
    found = cs_setup.doctor_checks(tmp_path / "missing.toml", None, "x.service")
    assert found[0]["fix"].startswith("run 'clipsync join'")


def test_unit_refuses_to_replace_a_different_one(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    unit_dir = tmp_path / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    (unit_dir / "clipsync-daemon.service").write_text("something else")
    lines: list[str] = []
    calls: list[list[str]] = []
    rc = cs_setup.install_user_unit(tmp_path / "c.toml", "clipsync-daemon.service", dry_run=False,
                                    say=lines.append, systemctl=lambda a: calls.append(a) or 0)
    assert rc == 1 and not calls and "not replacing" in lines[-1]
    rc = cs_setup.install_user_unit(tmp_path / "c.toml", "test-unit.service", dry_run=False,
                                    say=lines.append, systemctl=lambda a: calls.append(a) or 0)
    assert rc == 0 and calls[-1] == ["systemctl", "--user", "enable", "--now", "test-unit.service"]
    text = (unit_dir / "test-unit.service").read_text()
    assert str(tmp_path / "c.toml") in text and "@REPO_DIR@" not in text
    # Again: the same unit is left as it is.
    rc = cs_setup.install_user_unit(tmp_path / "c.toml", "test-unit.service", dry_run=False,
                                    say=lines.append, systemctl=lambda a: 0)
    assert rc == 0 and "already installed" in lines[-2]


def test_the_approver_becomes_a_peer_at_the_address_that_answered(tmp_path, approver):
    run = Run(join_args(tmp_path, approver))
    code = wait_for(run.shown_code)
    approver.approve_join(wait_for(approver.pair_requests)[0]["room"], code)
    assert run.wait() == 0
    cfg = load_config(tmp_path / "cfg" / "config.toml")
    assert [(p.device_id, p.address, p.will_hub) for p in cfg.peers] == [
        ("laptop", f"127.0.0.1:{approver._config.port}", True)
    ]
