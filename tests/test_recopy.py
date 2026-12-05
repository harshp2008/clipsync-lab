"""The re-copy rules, the control socket and its commands, and ignored file copies.

Rule 1: copying always syncs.  Rule 2: not when it equals the current item.
Rule 3: pasting never syncs (``clipsync ignore-next``).

Fake clipboards and fake xclip/wl runners only: the real clipboard is never touched.
"""

from __future__ import annotations

import logging
import os
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from clipsync import cli, control
from clipsync.clipboard import (
    ClipboardError,
    FakeClipboard,
    WlClipboardBackend,
    XclipClipboardBackend,
    is_local_file_list,
)
from clipsync.config import ConfigError, DaemonConfig, load_config
from clipsync.control import ControlServer, request, run_cli, socket_path
from clipsync.daemon import ClipboardDaemon, main
from clipsync.engine import SyncEngine
from clipsync.protocol import (
    ClipMessage,
    decode_frame,
    encode_frame,
    image_payload,
    text_payload,
)
from clipsync.state_transport import MeshStateTransport
from clipsync.transport import make_pair
from meshcore.config import GroupConfig, MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node
from tests.ports import free_port

ROOT = Path(__file__).resolve().parents[1]
PNG = b"\x89PNG\r\n\x1a\n" + b"\xcd" * 32


@pytest.fixture
def logs(caplog):
    """Everything clipsync and meshcore log, at DEBUG.

    The handler goes on every logger itself: with the ROS pytest plugins on this
    laptop loggers do not propagate, so a root handler sees nothing and "not in the
    log" would pass for the wrong reason.
    """
    loggers = [
        logging.getLogger(name)
        for name in list(logging.root.manager.loggerDict)
        if name.split(".")[0] in ("clipsync", "meshcore")
    ]
    levels = [logger.level for logger in loggers]
    caplog.set_level(logging.DEBUG)
    for logger in loggers:
        logger.setLevel(logging.DEBUG)
        logger.addHandler(caplog.handler)
    try:
        yield caplog
    finally:
        for logger, level in zip(loggers, levels):
            logger.removeHandler(caplog.handler)
            logger.setLevel(level)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Rig:
    """One engine, its fake clipboard and what the other end received."""

    def __init__(self, **options) -> None:
        self.clip = FakeClipboard()
        ours, self.peer = make_pair()
        self.transport = ours
        self.clock = Clock()
        self.engine = SyncEngine("lap", self.clip, ours, monotonic=self.clock, **options)
        self._remote_seq = 0

    def sent(self) -> list:
        return [decode_frame(frame).payload for frame in self.peer.recv()]

    def texts(self) -> list[str]:
        return [payload.text for payload in self.sent()]

    def copy(self, text: str) -> list[str]:
        """The user copies ``text``; return what that put on the wire."""
        self.clip.set_payload(text_payload(text))
        self.engine.poll_once()
        return self.texts()

    def remote(self, text: str):
        self._remote_seq += 1
        message = ClipMessage(origin="phone", seq=self._remote_seq, payload=text_payload(text))
        self.peer.send(encode_frame(message))
        return self.engine.poll_once()


# -- rule 1: copying always syncs ----------------------------------------------


def test_rule1_recopying_an_older_item_syncs_again() -> None:
    rig = Rig()
    assert rig.copy("A") == ["A"]
    assert rig.copy("B") == ["B"]
    assert rig.copy("A") == ["A"]


def test_rule1_applies_to_images_and_to_items_that_came_from_another_device() -> None:
    rig = Rig()
    rig.remote("from phone")
    assert rig.copy("local") == ["local"]
    assert rig.copy("from phone") == ["from phone"]
    for payload in (image_payload(PNG, "image/png"), text_payload("x"), image_payload(PNG, "image/png")):
        rig.clip.set_payload(payload)
        rig.engine.poll_once()
        assert rig.sent() == [payload]


# -- rule 2: equal to the current item -----------------------------------------


def test_rule2_same_item_twice_in_a_row_is_sent_once() -> None:
    rig = Rig()
    assert rig.copy("A") == ["A"]
    assert rig.copy("A") == []


def test_rule2_an_item_received_from_another_device_is_not_sent_back() -> None:
    rig = Rig()
    rig.remote("theirs")
    assert rig.texts() == []
    assert rig.copy("theirs") == []


def test_rule2_compares_with_the_group_value_not_the_last_local_change() -> None:
    rig = Rig()
    rig.copy("A")
    rig.engine.arm_ignore_next()
    assert rig.copy("pasted old item") == []
    # The others still hold A, so copying A again has nothing to sync.
    rig.clip.set_payload(text_payload("A"))
    stats = rig.engine.poll_once()
    assert stats.suppressed == 1 and rig.texts() == []


def test_rule2_group_value_counts_even_if_writing_it_here_failed() -> None:
    rig = Rig()
    rig.copy("mine")
    rig.clip.fail_write = True
    assert rig.remote("theirs").clipboard_errors == 1
    assert rig.copy("theirs") == []
    assert rig.copy("mine") == ["mine"]


# -- rule 3: ignore-next -------------------------------------------------------


def test_rule3_ignore_next_then_set_does_not_sync_and_is_one_shot() -> None:
    rig = Rig()
    rig.copy("A")
    rig.copy("B")
    rig.engine.arm_ignore_next()
    rig.clip.set_payload(text_payload("A"))
    stats = rig.engine.poll_once()
    assert (stats.sent, stats.suppressed) == (0, 1)
    for _ in range(3):
        assert rig.engine.poll_once().sent == 0
    assert rig.texts() == []
    assert rig.copy("C") == ["C"]


@pytest.mark.parametrize(("wait", "sent"), [(2.9, []), (3.1, ["old"])])
def test_rule3_the_arm_expires_after_three_seconds(wait: float, sent: list[str]) -> None:
    rig = Rig()
    rig.copy("now")
    rig.engine.arm_ignore_next()
    rig.clock.now += wait
    assert rig.copy("old") == sent


def test_rule3_a_copy_not_yet_polled_is_sent_and_does_not_use_up_the_arm() -> None:
    rig = Rig()
    rig.copy("A")
    rig.clip.set_payload(text_payload("copied just before the paste"))
    rig.engine.arm_ignore_next()
    assert rig.texts() == ["copied just before the paste"]
    assert rig.copy("pasted") == []


def test_rule3_an_arriving_remote_item_does_not_use_up_the_arm() -> None:
    rig = Rig()
    rig.engine.arm_ignore_next()
    rig.remote("theirs")
    assert rig.copy("pasted") == []
    assert rig.copy("next") == ["next"]


def test_rule3_a_paste_equal_to_the_current_item_still_uses_up_the_arm() -> None:
    rig = Rig()
    rig.copy("A")
    rig.engine.arm_ignore_next()
    rig.copy("x")  # ignored; current stays A
    rig.engine.arm_ignore_next()
    assert rig.copy("A") == []
    assert rig.copy("B") == ["B"]


def test_rule3_an_empty_read_does_not_use_up_the_arm() -> None:
    rig = Rig()
    rig.engine.arm_ignore_next()
    rig.clip.clear()
    rig.engine.poll_once()
    assert rig.copy("pasted") == []


# -- memory and off modes ------------------------------------------------------


def test_memory_mode_does_not_resend_anything_seen_before() -> None:
    rig = Rig(repeat_suppression="memory")
    assert rig.copy("A") == ["A"]
    rig.remote("R")
    assert rig.copy("B") == ["B"]
    assert rig.copy("A") == []
    assert rig.copy("R") == []
    assert rig.copy("C") == ["C"]


def test_memory_mode_keeps_only_the_newest_items() -> None:
    rig = Rig(repeat_suppression="memory", memory_size=2)
    for text in ("A", "B", "C"):
        rig.copy(text)
    assert len(rig.engine._memory) == 2
    assert rig.copy("A") == ["A"]


def test_memory_holds_hashes_only_and_only_in_memory_mode() -> None:
    exact = Rig()
    exact.copy("A")
    assert not exact.engine._memory
    memory = Rig(repeat_suppression="memory")
    memory.copy("a secret")
    assert list(memory.engine._memory) == [text_payload("a secret").content_hash()]


def test_off_mode_ignores_ignore_next_and_keeps_echo_prevention() -> None:
    rig = Rig(repeat_suppression="off")
    assert rig.copy("A") == ["A"]
    rig.engine.arm_ignore_next()
    assert rig.copy("B") == ["B"]
    assert rig.copy("B") == []  # unchanged clipboard
    rig.remote("theirs")
    for _ in range(3):
        assert rig.engine.poll_once().sent == 0
    assert rig.texts() == []


def test_off_mode_does_not_compare_with_the_current_item() -> None:
    rig = Rig(repeat_suppression="off")
    rig.copy("mine")
    rig.clip.fail_write = True
    rig.remote("theirs")
    assert rig.copy("theirs") == ["theirs"]


@pytest.mark.parametrize(
    "options",
    [{"repeat_suppression": "sometimes"}, {"ignore_next_window": 0}, {"memory_size": 0}],
)
def test_engine_rejects_bad_suppression_options(options: dict) -> None:
    with pytest.raises(ValueError):
        Rig(**options)


# -- send: bypasses everything -------------------------------------------------


@pytest.mark.parametrize("mode", ["exact", "memory", "off"])
def test_send_pushes_even_the_current_item(mode: str) -> None:
    rig = Rig(repeat_suppression=mode)
    rig.copy("A")
    assert rig.engine.send_now() == "sent"
    assert rig.engine.send_now() == "sent"
    assert rig.texts() == ["A", "A"]
    assert rig.engine.poll_once().sent == 0


def test_send_pushes_a_suppressed_item_and_makes_it_current() -> None:
    rig = Rig()
    rig.copy("A")
    rig.engine.arm_ignore_next()
    assert rig.copy("old") == []
    assert rig.engine.send_now() == "sent"
    assert rig.texts() == ["old"]
    assert rig.copy("A") == ["A"]


def test_send_reports_why_nothing_went() -> None:
    rig = Rig()
    assert rig.engine.send_now() == "empty"
    rig.clip.set_payload(text_payload("pw"))
    rig.clip.sensitive = True
    assert rig.engine.send_now() == "sensitive"
    rig.clip.sensitive = False
    rig.clip.fail_read = True
    assert rig.engine.send_now() == "read_error"
    assert rig.texts() == []


def test_send_while_the_transport_is_down_is_queued() -> None:
    rig = Rig()
    rig.transport.disconnect()
    rig.clip.set_payload(text_payload("later"))
    assert rig.engine.send_now() == "queued"


# -- the daemon's replies ------------------------------------------------------


def make_daemon(**config) -> tuple[ClipboardDaemon, FakeClipboard, object]:
    clip = FakeClipboard()
    ours, peer = make_pair()
    settings = DaemonConfig(
        device_id="lap", token="tok", relay_url="ws://127.0.0.1:1/", **config
    )
    return ClipboardDaemon(settings, clipboard=clip, transport=ours), clip, peer


def test_daemon_replies_carry_the_exit_codes() -> None:
    daemon, clip, _peer = make_daemon()
    assert daemon.handle_control("send")[0] == control.EXIT_NOTHING_TO_SEND
    clip.set_payload(text_payload("hello"))
    assert daemon.handle_control("send")[0] == control.EXIT_OK
    clip.sensitive = True
    assert daemon.handle_control("send")[0] == control.EXIT_NOTHING_TO_SEND
    clip.sensitive = False
    clip.fail_read = True
    assert daemon.handle_control("send")[0] == control.EXIT_OTHER
    assert daemon.handle_control("ignore-next")[0] == control.EXIT_OK
    assert daemon.handle_control("nonsense")[0] == control.EXIT_OTHER


def test_daemon_send_while_disconnected_is_an_error_not_a_false_ok() -> None:
    daemon, clip, _peer = make_daemon()
    clip.set_payload(text_payload("hello"))
    daemon.close()
    assert daemon.handle_control("send")[0] == control.EXIT_OTHER
    assert daemon.handle_control("ignore-next")[0] == control.EXIT_OK


def test_daemon_uses_the_configured_mode() -> None:
    daemon, clip, peer = make_daemon(repeat_suppression="memory")
    for text in ("A", "B", "A"):
        clip.set_payload(text_payload(text))
        daemon.poll_once()
    assert [decode_frame(f).payload.text for f in peer.recv()] == ["A", "B"]


# -- the control socket and the commands ---------------------------------------


@pytest.fixture
def sock_path(tmp_path: Path) -> Path:
    # Unix socket paths are limited to about 107 bytes.
    path = tmp_path / "c.sock"
    if len(str(path)) > 100:
        path = Path(os.environ["XDG_RUNTIME_DIR"]) / f"t{os.getpid()}-{time.monotonic_ns()}.sock"
    return path


@pytest.fixture
def served(sock_path: Path):
    daemon, clip, peer = make_daemon()
    server = ControlServer(sock_path, daemon.handle_control)
    server.start()
    try:
        yield daemon, clip, peer, sock_path
    finally:
        server.close()
        daemon.close()


def test_socket_is_private(served) -> None:
    *_, path = served
    info = os.lstat(path)
    assert stat.S_ISSOCK(info.st_mode)
    assert stat.S_IMODE(info.st_mode) == 0o600


def test_socket_directory_is_created_private(tmp_path: Path, sock_path: Path) -> None:
    path = sock_path.parent / "rt" / "c.sock"
    server = ControlServer(path, lambda _c: (0, "ok"))
    server.start()
    try:
        assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    finally:
        server.close()
    assert not path.exists()


def test_commands_exit_0_and_3_through_the_socket(served, capsys) -> None:
    daemon, clip, peer, path = served
    assert run_cli(["send", "--socket", str(path)]) == 3
    assert "nothing to send" in capsys.readouterr().err
    clip.set_payload(text_payload("one"))
    daemon.poll_once()
    assert cli.main(["send", "--socket", str(path)]) == 0
    assert main(["ignore-next", "--socket", str(path)]) == 0
    clip.set_payload(text_payload("pasted"))
    daemon.poll_once()
    assert [decode_frame(f).payload.text for f in peer.recv()] == ["one", "one"]
    assert capsys.readouterr().out == ""
    clip.sensitive = True
    assert run_cli(["send", "--socket", str(path)]) == 3


def test_commands_find_the_socket_from_the_environment(served, monkeypatch) -> None:
    *_, path = served
    monkeypatch.setenv(control.SOCKET_ENV, str(path))
    assert run_cli(["ignore-next"]) == 0


def test_socket_path_resolution() -> None:
    assert socket_path({"XDG_RUNTIME_DIR": "/run/u"}) == Path("/run/u/clipsync/control.sock")
    assert socket_path({"XDG_RUNTIME_DIR": "/r", control.SOCKET_ENV: "/s"}) == Path("/s")
    assert socket_path({}) is None


def test_exit_2_when_no_daemon_is_running(sock_path: Path, monkeypatch, capsys) -> None:
    for command in ("send", "ignore-next"):
        assert run_cli([command, "--socket", str(sock_path)]) == 2
    assert "daemon not running" in capsys.readouterr().err
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    assert run_cli(["send"]) == 2


def leave_stale_socket(path: Path) -> None:
    dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    dead.bind(str(path))
    dead.close()


def test_exit_2_for_a_socket_left_by_a_dead_daemon(sock_path: Path) -> None:
    leave_stale_socket(sock_path)
    assert run_cli(["send", "--socket", str(sock_path)]) == 2


def test_exit_4_for_a_failed_send_bad_usage_and_a_bad_reply(served, sock_path, monkeypatch) -> None:
    _daemon, clip, _peer, path = served
    clip.fail_read = True
    assert run_cli(["send", "--socket", str(path)]) == 4
    # argparse's own exit status is 2, which would read as "daemon not running".
    assert run_cli(["send", "--no-such-option"]) == 4
    assert run_cli(["send", "--help"]) == 0

    other = ControlServer(sock_path.with_name("o.sock"), lambda _c: (7, "?"))
    other.start()
    try:
        assert run_cli(["send", "--socket", str(other.path)]) == 4
    finally:
        other.close()


def test_exit_4_when_the_daemon_does_not_answer(sock_path: Path) -> None:
    mute = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    mute.bind(str(sock_path))
    mute.listen(1)
    try:
        assert request("send", sock_path, timeout=0.2)[0] == 4
    finally:
        mute.close()


def test_a_handler_crash_answers_4_and_the_server_lives(sock_path: Path) -> None:
    def handler(command: str):
        if command == "send":
            raise RuntimeError("boom")
        return 0, "ok"

    server = ControlServer(sock_path, handler)
    server.start()
    try:
        assert request("send", sock_path)[0] == 4
        assert request("ignore-next", sock_path)[0] == 0
        assert request("rm-everything", sock_path)[0] == 4
    finally:
        server.close()


def test_a_silent_client_does_not_block_others(served) -> None:
    *_, path = served
    idle = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    idle.connect(str(path))
    try:
        assert request("ignore-next", path, timeout=0.8)[0] == 0
    finally:
        idle.close()


def test_replies_come_well_under_100_ms(served) -> None:
    daemon, clip, _peer, path = served
    clip.set_payload(text_payload("x"))
    daemon.poll_once()
    for command in ("ignore-next", "send"):
        times = []
        for _ in range(5):
            started = time.perf_counter()
            assert request(command, path)[0] == 0
            times.append(time.perf_counter() - started)
        # The best of five: this checks the design, not the machine's load.
        assert min(times) < 0.1, times


def test_command_process_does_not_import_the_daemon(sock_path: Path) -> None:
    program = (
        "import sys; from clipsync.cli import main; "
        f"code = main(['send', '--socket', {str(sock_path)!r}]); "
        "heavy = [m for m in ('clipsync.daemon', 'meshcore', 'websockets', 'cryptography') "
        "if m in sys.modules]; print(code, heavy)"
    )
    done = subprocess.run(
        [sys.executable, "-c", program], cwd=ROOT, capture_output=True, text=True, timeout=60
    )
    assert done.stdout.strip() == "2 []", done.stderr


def test_a_stale_socket_is_replaced(sock_path: Path) -> None:
    leave_stale_socket(sock_path)
    server = ControlServer(sock_path, lambda _c: (0, "new"))
    server.start()
    try:
        assert request("send", sock_path) == (0, "new")
    finally:
        server.close()


def test_a_live_socket_is_not_taken_over(sock_path: Path) -> None:
    first = ControlServer(sock_path, lambda _c: (0, "first"))
    first.start()
    second = ControlServer(sock_path, lambda _c: (0, "second"))
    try:
        with pytest.raises(OSError):
            second.start()
        second.close()
        assert request("send", sock_path) == (0, "first")
    finally:
        first.close()


def test_a_file_that_is_not_a_socket_is_left_alone(sock_path: Path) -> None:
    sock_path.write_text("keep me")
    with pytest.raises(OSError):
        ControlServer(sock_path, lambda _c: (0, "")).start()
    assert sock_path.read_text() == "keep me"


def test_running_daemon_serves_commands_and_removes_its_socket(
    tmp_path: Path, sock_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv(control.SOCKET_ENV, str(sock_path))
    config = tmp_path / "c.toml"
    config.write_text(
        'device_id = "lap"\nrelay_url = "ws://127.0.0.1:1/"\ntoken = "tok"\n'
        "poll_interval = 0.01\n"
    )
    clip = FakeClipboard(payload=text_payload("here"))
    ours, peer = make_pair()
    stop = threading.Event()
    result: list[int] = []
    thread = threading.Thread(
        target=lambda: result.append(
            main(
                ["--config", str(config)],
                clipboard_factory=lambda _c: clip,
                transport_factory=lambda _c: ours,
                stop_event=stop,
            )
        )
    )
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while request("send", sock_path)[0] != 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert request("send", sock_path)[0] == 0
    finally:
        stop.set()
        thread.join(timeout=10)
    assert result == [0]
    assert not sock_path.exists()
    assert peer.recv()


def test_once_mode_opens_no_socket(tmp_path: Path, sock_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(control.SOCKET_ENV, str(sock_path))
    monkeypatch.setattr(
        "clipsync.daemon.ControlServer", lambda *a: pytest.fail("no socket with --once")
    )
    config = tmp_path / "c.toml"
    config.write_text('device_id = "lap"\nrelay_url = "ws://127.0.0.1:1/"\ntoken = "tok"\n')
    ours, _peer = make_pair()
    assert (
        main(
            ["--config", str(config), "--once"],
            clipboard_factory=lambda _c: FakeClipboard(),
            transport_factory=lambda _c: ours,
        )
        == 0
    )


# -- configuration -------------------------------------------------------------


def write_config(tmp_path: Path, extra: str) -> Path:
    path = tmp_path / "c.toml"
    path.write_text('device_id = "lap"\nrelay_url = "ws://127.0.0.1:1/"\ntoken = "tok"\n' + extra)
    return path


def test_config_defaults_and_values(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path, ""))
    assert (config.repeat_suppression, config.ignore_next_window, config.memory_size) == (
        "exact",
        3.0,
        1000,
    )
    config = load_config(
        write_config(
            tmp_path, 'repeat_suppression = "memory"\nignore_next_window = 5\nmemory_size = 10\n'
        )
    )
    assert (config.repeat_suppression, config.ignore_next_window, config.memory_size) == (
        "memory",
        5.0,
        10,
    )
    assert load_config(write_config(tmp_path, 'repeat_suppression = "off"\n')).repeat_suppression == "off"


@pytest.mark.parametrize(
    "line",
    [
        'repeat_suppression = "none"',
        "repeat_suppression = true",
        "ignore_next_window = 0",
        "memory_size = 0",
        "memory_size = 1.5",
    ],
)
def test_config_rejects_bad_values(tmp_path: Path, line: str) -> None:
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, line + "\n"))


# -- file copies ---------------------------------------------------------------

SECRET_NAME = "tax-return-2026.pdf"
FILE_URI = f"file:///home/someone/{SECRET_NAME}".encode()
FILE_PATH = f"/home/someone/{SECRET_NAME}".encode()


class Selection:
    """A fake xclip / wl-paste serving several targets at once."""

    def __init__(self, targets: dict[str, bytes]) -> None:
        self.targets = targets
        self.reads: list[str] = []

    def run(self, argv, stdin=None, timeout=None):
        if "TARGETS" in argv or "--list-types" in argv:
            return 0, "\n".join(self.targets).encode(), b""
        wanted = argv[-1]
        self.reads.append(wanted)
        return 0, self.targets[wanted], b""


# What Nautilus 46 offers after Ctrl+C on a file (observed): the paths come as text too.
NAUTILUS = {
    "x-special/gnome-copied-files": b"copy\n" + FILE_URI,
    "text/uri-list": FILE_URI + b"\r\n",
    "UTF8_STRING": FILE_PATH,
    "text/plain;charset=utf-8": FILE_PATH,
}
URI_LIST_ONLY = {"text/uri-list": b"# comment\r\n" + FILE_URI + b"\r\n"}


@pytest.mark.parametrize("backend", [XclipClipboardBackend, WlClipboardBackend])
@pytest.mark.parametrize("offered", [NAUTILUS, URI_LIST_ONLY], ids=["nautilus", "uri-list"])
def test_file_copy_is_ignored_silently(backend, offered, logs) -> None:
    selection = Selection(offered)
    clip = backend(runner=selection)
    ours, peer = make_pair()
    engine = SyncEngine("lap", clip, ours)
    stats = engine.poll_once()
    assert (stats.sent, stats.clipboard_errors, stats.dropped_invalid) == (0, 0, 0)
    assert peer.recv() == [] and engine.last_clipboard_error is None
    assert engine.send_now() == "empty"
    assert SECRET_NAME not in logs.text
    assert not [r for r in logs.records if r.levelno >= logging.WARNING]
    if offered is NAUTILUS:
        assert selection.reads == []  # the names are never even read


@pytest.mark.parametrize("backend", [XclipClipboardBackend, WlClipboardBackend])
def test_a_link_in_a_uri_list_still_syncs(backend) -> None:
    clip = backend(runner=Selection({"text/uri-list": b"https://example.org/page\r\n"}))
    assert clip.read() == text_payload("https://example.org/page\r\n", "text/uri-list")


@pytest.mark.parametrize("backend", [XclipClipboardBackend, WlClipboardBackend])
def test_an_image_offered_with_file_formats_still_syncs(backend) -> None:
    clip = backend(runner=Selection({**NAUTILUS, "image/png": PNG}))
    assert clip.read() == image_payload(PNG, "image/png")


def test_text_that_merely_mentions_a_file_still_syncs() -> None:
    clip = XclipClipboardBackend(runner=Selection({"UTF8_STRING": FILE_URI}))
    assert clip.read() == text_payload(FILE_URI.decode())


def test_local_file_list_detection() -> None:
    assert is_local_file_list(b"FILE:///a\nfile:///b\n")
    assert not is_local_file_list(b"file:///a\nhttps://example.org\n")
    assert not is_local_file_list(b"# nothing\n\n")


def test_an_empty_wayland_clipboard_is_empty_not_an_error() -> None:
    class Empty:
        def run(self, argv, stdin=None, timeout=None):
            return 1, b"", b"Nothing is copied\n"

    ours, _peer = make_pair()
    assert SyncEngine("lap", WlClipboardBackend(runner=Empty()), ours).send_now() == "empty"


@pytest.mark.parametrize("backend", [XclipClipboardBackend, WlClipboardBackend])
def test_password_manager_hint_marks_the_clipboard_sensitive(backend) -> None:
    secret = Selection({"UTF8_STRING": b"pw", "x-kde-passwordManagerHint": b"secret"})
    assert backend(runner=secret).is_sensitive()
    assert not backend(runner=Selection({"UTF8_STRING": b"pw"})).is_sensitive()


def test_sensitive_check_failure_is_a_read_error() -> None:
    class Broken:
        def run(self, argv, stdin=None, timeout=None):
            raise ClipboardError("no display")

    ours, _peer = make_pair()
    assert SyncEngine("lap", XclipClipboardBackend(runner=Broken()), ours).send_now() == "read_error"


# -- clips marked secret -------------------------------------------------------

HINT = "x-kde-passwordManagerHint"
PASSWORD = "Heron-Basalt-73"


def secret_selection(value: bytes = b"secret") -> Selection:
    # xclip reads UTF8_STRING, wl-paste the MIME type.
    raw = PASSWORD.encode()
    return Selection({"UTF8_STRING": raw, "text/plain": raw, HINT: value})


@pytest.mark.parametrize("backend", [XclipClipboardBackend, WlClipboardBackend])
@pytest.mark.parametrize("mode", ["exact", "memory", "off"])
def test_automatic_sync_skips_a_secret_clip_without_logging_it(backend, mode, logs) -> None:
    ours, peer = make_pair()
    engine = SyncEngine("lap", backend(runner=secret_selection()), ours, repeat_suppression=mode)
    stats = engine.poll_once()
    assert (stats.sent, stats.suppressed, stats.clipboard_errors) == (0, 1, 0)
    assert engine.poll_once().suppressed == 0  # reported once, not on every poll
    assert peer.recv() == []
    assert "clipboard change not sent: marked secret" in logs.text
    assert PASSWORD not in logs.text
    assert text_payload(PASSWORD).content_hash() not in logs.text


@pytest.mark.parametrize("backend", [XclipClipboardBackend, WlClipboardBackend])
@pytest.mark.parametrize("value", [b"secret\n", b"secret\0"])
def test_a_terminated_secret_value_counts(backend, value) -> None:
    clip = backend(runner=secret_selection(value))
    clip.read()
    assert clip.read_was_secret


@pytest.mark.parametrize("backend", [XclipClipboardBackend, WlClipboardBackend])
def test_a_hint_with_another_value_still_syncs(backend) -> None:
    ours, peer = make_pair()
    SyncEngine("lap", backend(runner=secret_selection(b"public")), ours).poll_once()
    assert [decode_frame(f).payload.text for f in peer.recv()] == [PASSWORD]


@pytest.mark.parametrize("backend", [XclipClipboardBackend, WlClipboardBackend])
def test_send_still_refuses_a_secret_clip_with_exit_3(backend) -> None:
    ours, peer = make_pair()
    config = DaemonConfig(device_id="lap", token="tok", relay_url="ws://127.0.0.1:1/")
    daemon = ClipboardDaemon(config, clipboard=backend(runner=secret_selection()), transport=ours)
    try:
        daemon.poll_once()
        assert daemon.handle_control("send")[0] == control.EXIT_NOTHING_TO_SEND
        assert peer.recv() == []
    finally:
        daemon.close()


def test_a_secret_clip_does_not_become_the_current_item() -> None:
    rig = Rig()
    assert rig.copy("A") == ["A"]
    rig.clip.sensitive = True
    assert rig.copy(PASSWORD) == []
    rig.clip.sensitive = False
    assert rig.copy("A") == []  # the group still holds A
    assert rig.copy("B") == ["B"]


def test_a_secret_paste_uses_up_ignore_next() -> None:
    rig = Rig()
    rig.engine.arm_ignore_next()
    rig.clip.sensitive = True
    assert rig.copy(PASSWORD) == []
    rig.clip.sensitive = False
    assert rig.copy("next") == ["next"]


def test_a_secret_arriving_between_the_checks_is_not_sent() -> None:
    class Changes(Selection):
        """The hint appears only after the content has been read."""

        def run(self, argv, stdin=None, timeout=None):
            result = super().run(argv, stdin, timeout)
            if argv[-1] == "UTF8_STRING":
                self.targets[HINT] = b"secret"
            return result

    ours, peer = make_pair()
    clip = XclipClipboardBackend(runner=Changes({"UTF8_STRING": PASSWORD.encode()}))
    SyncEngine("lap", clip, ours).poll_once()
    assert peer.recv() == []


def test_an_unreadable_hint_sends_nothing_and_is_tried_again() -> None:
    class Unreadable(Selection):
        broken = True

        def run(self, argv, stdin=None, timeout=None):
            if self.broken and argv[-1] == HINT:
                return 1, b"", b"X error"
            return super().run(argv, stdin, timeout)

    runner = Unreadable({"UTF8_STRING": b"ok", HINT: b"public"})
    ours, peer = make_pair()
    engine = SyncEngine("lap", XclipClipboardBackend(runner=runner), ours)
    assert engine.poll_once().clipboard_errors == 1
    assert peer.recv() == []
    runner.broken = False
    engine.poll_once()
    assert [decode_frame(f).payload.text for f in peer.recv()] == ["ok"]


# -- nothing about the content reaches the logs --------------------------------


def test_no_clipboard_content_or_secrets_in_logs(sock_path: Path, logs, capsys) -> None:
    secrets = ["Zebra-Quartz-91", "Walrus-Onyx-17", "tok-Platypus-55"]
    clip = FakeClipboard()
    ours, peer = make_pair()
    config = DaemonConfig(
        device_id="lap",
        token=secrets[2],
        relay_url="ws://127.0.0.1:1/",
        repeat_suppression="memory",
    )
    daemon = ClipboardDaemon(config, clipboard=clip, transport=ours)
    server = ControlServer(sock_path, daemon.handle_control)
    server.start()
    try:
        for text in (secrets[0], secrets[1], secrets[0]):
            clip.set_payload(text_payload(text))
            daemon.poll_once()
        request("ignore-next", sock_path)
        clip.set_payload(text_payload(secrets[1] + "!"))
        daemon.poll_once()
        request("send", sock_path)
        peer.send(encode_frame(ClipMessage(origin="phone", seq=1, payload=text_payload(secrets[1]))))
        daemon.poll_once()
        clip.sensitive = True
        request("send", sock_path)
    finally:
        server.close()
    output = logs.text + "".join(capsys.readouterr())
    assert "clipboard change not sent" in output and "ignore-next armed" in output
    for secret in secrets:
        assert secret not in output
        assert text_payload(secret).content_hash() not in output


# -- end to end over a real hub ------------------------------------------------


def test_rules_over_a_real_hub(tmp_path: Path) -> None:
    token = "t" * 32
    hub = HubServer(groups=(GroupConfig("g", token),), host="127.0.0.1", port=0)
    hub.start()
    daemons: list[ClipboardDaemon] = []
    clips: list[FakeClipboard] = []
    nodes: list[Node] = []
    try:
        for name in ("lap", "other"):
            node = Node(
                MeshConfig(
                    device_id=name,
                    name=name,
                    group_id="g",
                    token=token,
                    e2e_key="A" * 43 + "=",
                    relay=RelayConfig(address=f"127.0.0.1:{hub.port}"),
                    bind="127.0.0.1",
                    port=free_port(),
                    heartbeat=0.2,
                    debounce=0.2,
                    state_dir=str(tmp_path / name),
                )
            )
            clip = FakeClipboard()
            daemon = ClipboardDaemon(
                DaemonConfig(device_id=name, token=token),
                clipboard=clip,
                transport=MeshStateTransport(node),
            )
            daemon.connect()
            nodes.append(node)
            clips.append(clip)
            daemons.append(daemon)
        lap, other = clips

        def pump_until(done, timeout: float = 15.0) -> None:
            deadline = time.monotonic() + timeout
            while True:
                for daemon in daemons:
                    daemon.poll_once()
                if done():
                    return
                assert time.monotonic() < deadline, "timed out"
                time.sleep(0.02)

        for text in ("A", "B", "A"):
            lap.set_payload(text_payload(text))
            pump_until(lambda: other.payload == text_payload(text))
        applied = nodes[1].state_stats.applied

        # send: the same content reaches the other device again as a new value.
        assert daemons[0].handle_control("send")[0] == 0
        pump_until(lambda: nodes[1].state_stats.applied > applied)
        applied = nodes[1].state_stats.applied

        # a paste: nothing is published
        published = nodes[0].state_stats.published
        daemons[0].handle_control("ignore-next")
        lap.set_payload(text_payload("B"))
        for _ in range(10):
            for daemon in daemons:
                daemon.poll_once()
            time.sleep(0.02)
        assert nodes[0].state_stats.published == published
        assert nodes[1].state_stats.applied == applied
        assert other.payload == text_payload("A")
    finally:
        for daemon in daemons:
            daemon.close()
        hub.stop()
