"""``clipsync join``, ``approve``, ``setup`` and ``doctor``: set a device up in one step.

Design: docs/design/easy-setup.md. The new device runs ``clipsync join`` and shows a
code; a device of the group runs ``clipsync approve`` and types it. The group's token
and key reach the new device sealed (meshcore.pairing), and are written only to files
of mode 0600. Nothing here prints, logs or passes on a token or a key.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from meshcore.addressing import default_state_dir
from meshcore.members import Identity, LogError, MemberStore, forget_group

__all__ = ["run_setup", "write_member_config"]

REPO_DIR = Path(__file__).resolve().parents[1]
UNIT_TEMPLATE = REPO_DIR / "deploy" / "clipsync-member.service"
DEFAULT_CONFIG = "~/.config/clipsync/config.toml"
DEFAULT_UNIT = "clipsync-daemon.service"
DEFAULT_PORT = 48765

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2


# -- files --------------------------------------------------------------------------


def _write_private(path: Path, text: str) -> None:
    """Write a new 0600 file. Never over an existing one, nor through a link."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def _q(text: str) -> str:
    """A TOML basic string (JSON's escapes are valid TOML)."""
    return json.dumps(str(text), ensure_ascii=True)


def write_member_config(
    path: Path,
    grant: dict[str, Any],
    *,
    name: str,
    kind: str,
    bind: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    will_hub: bool = False,
    state_dir: str | None = None,
    extra: str = "",
) -> list[Path]:
    """Write the config and its two secret files. Returns the paths written."""
    stem = path.stem
    token_file = path.with_name(f"{stem}.token")
    key_file = path.with_name(f"{stem}.key")
    for existing in (path, token_file, key_file):
        if existing.exists():
            raise FileExistsError(f"{existing} exists already: not overwriting it")
    is_relay = kind == "relay"
    lines = [
        "# Written by 'clipsync join' (docs/design/easy-setup.md). The token and key are in",
        "# the two files next to this one (mode 0600). Edit freely; run 'clipsync doctor' after.",
        f"device_id = {_q(grant['device_id'])}",
        f"name = {_q(name)}",
    ]
    if is_relay:
        lines += [
            'role = "relay"',
            'token = "not-used-by-the-relay"',
            f"bind = {_q(bind)}",
            f"port = {int(port)}",
        ]
    else:
        lines += [
            f"group_id = {_q(grant['group'])}",
            f"kind = {_q(kind)}",
            f"token_file = {_q(token_file.name)}",
            f"e2e_key_file = {_q(key_file.name)}",
            f"bind = {_q(bind)}",
            f"port = {int(port)}",
            f"will_hub = {'true' if will_hub else 'false'}",
            "mesh = true",
            "poll_interval = 0.2",
        ]
    if state_dir is not None:
        lines.append(f"state_dir = {_q(state_dir)}")
    if extra:
        lines.append(extra.rstrip("\n"))
    relay = grant.get("relay")
    if not is_relay and isinstance(relay, dict) and relay.get("address"):
        lines += ["", "[relay]", f"address = {_q(relay['address'])}",
                  f"device_id = {_q(relay.get('device_id') or 'relay')}"]
    if is_relay:
        # The relay serves the group with its token (it never holds the key).
        lines += ["", "[[serve_groups]]", f"id = {_q(grant['group'])}", f"token = {_q(grant['token'])}"]
    else:
        peers = list(grant.get("peers") or [])
        by, reached = grant.get("by"), grant.get("reached")
        known_ids = {p.get("device_id") for p in peers if isinstance(p, dict)}
        if grant.get("via") == "self" and by and reached and by not in known_ids:
            # The approver was reached at this address: it is the first device to ask.
            peers.insert(0, {"device_id": by, "name": by, "address": reached, "will_hub": True})
        for peer in peers:
            if not isinstance(peer, dict) or not peer.get("device_id"):
                continue
            if not peer.get("address") and not peer.get("addresses"):
                continue
            lines += ["", "[[peers]]", f"device_id = {_q(peer['device_id'])}",
                      f"name = {_q(peer.get('name') or peer['device_id'])}"]
            if peer.get("address"):
                lines.append(f"address = {_q(peer['address'])}")
            lines.append(f"will_hub = {'true' if peer.get('will_hub', True) else 'false'}")
            for addr in peer.get("addresses") or []:
                lines += ["", "[[peers.addresses]]", f"kind = {_q(addr['kind'])}",
                          f"host = {_q(addr['host'])}"]
                if addr.get("port"):
                    lines.append(f"port = {int(addr['port'])}")
    written: list[Path] = []
    if not is_relay:
        _write_private(token_file, grant["token"] + "\n")
        written.append(token_file)
        if grant.get("e2e_key"):
            _write_private(key_file, grant["e2e_key"] + "\n")
            written.append(key_file)
    _write_private(path, "\n".join(lines) + "\n")
    written.append(path)
    return written


# -- this machine -------------------------------------------------------------------


def has_desktop(env: dict[str, str] | None = None) -> bool:
    env = dict(os.environ) if env is None else env
    return bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def tailscale_ip(run: Callable[[list[str]], str] | None = None) -> str | None:
    if run is None:
        if shutil.which("tailscale") is None:
            return None

        def run(argv: list[str]) -> str:
            done = subprocess.run(argv, capture_output=True, timeout=5.0, check=False)
            return done.stdout.decode("ascii", "replace")

    try:
        out = run(["tailscale", "ip", "-4"]).split()
    except (OSError, subprocess.SubprocessError):
        return None
    return out[0] if out and out[0].startswith("100.") else None


def unit_text(config: Path, *, python: str = sys.executable) -> str:
    """The user unit from deploy/clipsync-member.service for this checkout and config."""
    text = UNIT_TEMPLATE.read_text(encoding="utf-8")
    text = text.replace("@REPO_DIR@", str(REPO_DIR))
    text = text.replace("/usr/bin/python3 -m clipsync.daemon", f"{python} -m clipsync.daemon")
    return text.replace("%h/.config/clipsync/member-laptop.toml", str(config))


def install_user_unit(
    config: Path, unit_name: str, *, dry_run: bool, say: Callable[[str], None],
    systemctl: Callable[[list[str]], int] | None = None,
) -> int:
    """Install and start the per-user unit. Refuses to replace a different unit."""
    unit_dir = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"
    unit = unit_dir / unit_name
    text = unit_text(config)
    if unit.exists():
        if unit.read_text(encoding="utf-8") == text:
            say(f"service: {unit} is already installed")
        else:
            say(f"service: {unit} exists and is different: not replacing it. "
                "Use --unit-name NAME for a second one.")
            return EXIT_FAIL
    elif dry_run:
        say(f"would install {unit} and run: systemctl --user enable --now {unit_name}")
        return EXIT_OK
    else:
        unit_dir.mkdir(parents=True, exist_ok=True)
        unit.write_text(text, encoding="utf-8")
        say(f"service: installed {unit}")
    if dry_run:
        return EXIT_OK
    run = systemctl or (lambda argv: subprocess.run(argv, check=False).returncode)
    if run(["systemctl", "--user", "daemon-reload"]) != 0 or run(
        ["systemctl", "--user", "enable", "--now", unit_name]
    ) != 0:
        say(f"service: could not start it. Try: systemctl --user enable --now {unit_name}")
        return EXIT_FAIL
    say(f"service: {unit_name} is enabled and running")
    return EXIT_OK


# -- clipsync join ------------------------------------------------------------------


def _set_aside(config: Path) -> None:
    """Rename a config and its secret files, so that a new join can write its own."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for path in (config, config.with_name(config.stem + ".token"), config.with_name(config.stem + ".key")):
        if path.exists():
            path.rename(path.with_name(f"{path.name}.old-{stamp}"))


def _keep_device_list(state_dir: Path, grant: dict[str, Any], say: Callable[[str], None]) -> None:
    """Start with the group's device list as the approving device has it."""
    group = grant["group"]
    forget_group(state_dir, group)
    entries = grant.get("log")
    if isinstance(entries, list) and entries:
        try:
            MemberStore.adopt(state_dir, group, entries)
        except LogError as exc:
            say(f"The device list was not usable ({exc}); the hub will send it again.")


def _join(args: argparse.Namespace, say: Callable[[str], None]) -> int:
    from meshcore import enroll
    from meshcore.pairing import Joiner, clean_device_id, format_code, make_info, pair_uri

    from .config import ConfigError, load_config

    config = Path(args.config).expanduser()
    if config.exists() and not args.again:
        try:
            load_config(config)
        except ConfigError as exc:
            say(f"{config} exists but does not load ({exc}). Fix or move it, then run again.")
            return EXIT_FAIL
        say(f"This device is set up already ({config}). Nothing to do; "
            "'clipsync doctor' checks it. To join again (after a removal): clipsync join --again")
        return EXIT_OK
    kind = "relay" if args.relay else (args.kind or "laptop")
    host = platform.node() or "device"
    device_id = clean_device_id(args.id or host)
    name = args.name or host
    state_dir = Path(args.state_dir).expanduser() if args.state_dir else default_state_dir()
    candidates = list(args.hub or [])
    if not args.no_tailscale:
        candidates += enroll.tailscale_candidates()
    bind = args.bind or ((tailscale_ip() or "127.0.0.1") if args.relay else "127.0.0.1")
    port = args.port or DEFAULT_PORT
    if args.dry_run:
        say(f"would join as {device_id!r} ({kind}), asking: {', '.join(candidates) or 'nobody (use --hub)'}")
        say(f"would write {config} and its token and key files (mode 0600)")
        if not args.no_service and not args.relay:
            return install_user_unit(config, args.unit_name, dry_run=True, say=say)
        return EXIT_OK
    if not candidates:
        say("No hub to ask. Name a device of the group: clipsync join --hub HOST[:PORT]")
        return EXIT_USAGE
    identity = Identity.load(state_dir)
    info = make_info(device_id=device_id, name=name, kind=kind,
                     role="relay" if args.relay else "device", sign=identity.sign.public,
                     box=identity.box.public)
    joiner = Joiner(info, identity.sign)
    say("")
    say(f"  Code: {format_code(joiner.code)}   (valid 10 minutes, one use)")
    say("")
    say("  On a device that is already in the group, run:  clipsync approve")
    say("  and type this code. Or scan:")
    try:
        from .qr import qr_text

        say(qr_text(pair_uri(joiner, candidates[0])) or "")
    except Exception:  # noqa: BLE001 - the QR code is a convenience
        pass
    say("  waiting for approval ...")
    try:
        grant = enroll.join(candidates, joiner, say=lambda text: say("  " + text))
    except enroll.JoinError as exc:
        say(f"Not joined: {exc}")
        return EXIT_FAIL
    except KeyboardInterrupt:
        say("Stopped. Nothing was written.")
        return EXIT_FAIL
    if grant.get("v") != 1 or not isinstance(grant.get("token"), str):
        say("Not joined: the approving device sent something this build does not understand.")
        return EXIT_FAIL
    try:
        if args.again:
            _set_aside(config)
        if not args.relay:
            _keep_device_list(state_dir, grant, say)
        write_member_config(
            config, grant, name=name, kind=kind, bind=bind, port=port,
            state_dir=args.state_dir,
        )
    except (OSError, KeyError) as exc:
        say(f"Joined, but the config could not be written: {type(exc).__name__}: {exc}")
        return EXIT_FAIL
    say(f"Joined group {grant['group']!r} as {grant['device_id']!r} (approved by "
        f"{grant.get('by', 'a device')}). Config: {config}")
    if args.relay:
        say("This is a relay. Start it with: sudo bash deploy/box/install.sh --apply "
            f"--config {config}")
        return EXIT_OK
    if args.no_service:
        say(f"Start it with: clipsync --config {config}")
        return EXIT_OK
    if not has_desktop():
        say("No desktop session here: the service is not installed. "
            f"Start it with: clipsync --config {config}")
        return EXIT_OK
    done = install_user_unit(config, args.unit_name, dry_run=False, say=say)
    if args.again and done == EXIT_OK:  # it may still run with the old membership
        subprocess.run(["systemctl", "--user", "restart", args.unit_name], check=False)
    return done


# -- clipsync devices, revoke ---------------------------------------------------------


def _ask_daemon(command: str, socket: str | None, *, timeout: float = 10.0) -> tuple[bool, str]:
    from .control import EXIT_OK as CONTROL_OK
    from .control import request

    code, text = request(command, Path(socket) if socket else None, timeout=timeout)
    return code == CONTROL_OK, text


def _devices(args: argparse.Namespace, say: Callable[[str], None]) -> int:
    ok, text = _ask_daemon("group list", args.socket)
    if not ok:
        say(f"clipsync devices: {text}")
        return EXIT_FAIL
    if args.json:
        say(text)
        return EXIT_OK
    devices = json.loads(text)
    for d in devices:
        notes = ["online" if d["online"] else "offline"]
        if d["self"]:
            notes.append("this device")
        if not d["listed"]:
            notes.append("manual config: not in the signed list")
        say(f"  {d['id']:<24} {d['name']} ({d['kind'] or 'device'}): {', '.join(notes)}")
    return EXIT_OK


def _revoke(args: argparse.Namespace, say: Callable[[str], None]) -> int:
    ok, text = _ask_daemon("group list", args.socket)
    if not ok:
        say(f"clipsync revoke: {text}")
        return EXIT_FAIL
    devices = json.loads(text)
    found = [d for d in devices if args.device in (d["id"], d["name"])]
    if len(found) != 1:
        say("No such device." if not found else "Several devices have that name: use the id.")
        say("Known: " + ", ".join(d["id"] for d in devices))
        return EXIT_USAGE
    gone = found[0]
    lost = [d["id"] for d in devices if not d["listed"] and d["id"] != gone["id"]]
    say(f"Remove {gone['name']} ({gone['kind'] or 'device'}, id {gone['id']}) and give the "
        "others a new key.")
    if lost:
        say("These have a manual config or an old build and will be cut off until they join "
            "again: " + ", ".join(lost))
    if not args.yes:
        if not sys.stdin.isatty():
            say("Not done: add --yes.")
            return EXIT_USAGE
        try:
            answer = input("Go on? [y/N] ")
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            say("Nothing changed.")
            return EXIT_FAIL
    ok, text = _ask_daemon(f"group revoke {gone['id']}", args.socket, timeout=30.0)
    if not ok:
        say(f"Not removed: {text}")
        return EXIT_FAIL
    say(f"{gone['name']} is out. The other devices change to the new key by themselves, also "
        "those that are off now. What it already received stays on it.")
    return EXIT_OK


# -- clipsync approve ---------------------------------------------------------------


def _approve(args: argparse.Namespace, say: Callable[[str], None]) -> int:
    from meshcore.pairing import PairingError, normalize_code

    from .control import EXIT_OK as CONTROL_OK
    from .control import request

    sock = Path(args.socket) if args.socket else None
    code, text = request("pair list", sock)
    if code != CONTROL_OK:
        say(f"clipsync approve: {text}")
        return EXIT_FAIL
    try:
        waiting = json.loads(text)
    except ValueError:
        say("clipsync approve: unexpected answer from the daemon")
        return EXIT_FAIL
    if args.device:
        waiting = [w for w in waiting if args.device in (w.get("id"), w.get("name"))]
    if not waiting:
        say("No device is waiting to join. Run 'clipsync join' on the new device first.")
        return EXIT_FAIL
    if len(waiting) > 1:
        for i, w in enumerate(waiting, 1):
            say(f"  {i}. {w['name']} ({w['kind']}, id {w['id']})")
        if not sys.stdin.isatty():
            say("Several devices are waiting: pick one with --device ID.")
            return EXIT_USAGE
        try:
            pick = int(input("Which one? ")) - 1
            chosen = waiting[pick]
        except (ValueError, IndexError, EOFError):
            say("Nothing approved.")
            return EXIT_FAIL
    else:
        chosen = waiting[0]
    role = " as a relay (it gets the token, never the key)" if chosen["role"] == "relay" else ""
    say(f"Waiting to join: {chosen['name']} ({chosen['kind']}, id {chosen['id']}){role}")
    typed = args.code
    if typed is None:
        try:
            typed = getpass.getpass("Code shown on that device: ")
        except (EOFError, KeyboardInterrupt):
            say("Nothing approved.")
            return EXIT_FAIL
    try:
        typed = normalize_code(typed)
    except PairingError as exc:
        say(str(exc))
        return EXIT_USAGE
    code, text = request(f"pair approve {chosen['room']} {typed}", sock, timeout=75.0)
    if code != CONTROL_OK:
        say(f"Not approved: {text}")
        return EXIT_FAIL
    try:
        record = json.loads(text)
    except ValueError:
        record = {"id": chosen["id"], "name": chosen["name"]}
    say(f"{record['name']} joined the group as {record['id']!r}.")
    return EXIT_OK


# -- clipsync setup (the first device) ------------------------------------------------


def _setup(args: argparse.Namespace, say: Callable[[str], None]) -> int:
    import secrets

    from cryptography.fernet import Fernet

    from meshcore.pairing import clean_device_id

    config = Path(args.config).expanduser()
    if config.exists():
        say(f"This device is set up already ({config}). Nothing to do.")
        return EXIT_OK
    if not args.new_group:
        say("To add this device to an existing group: clipsync join. "
            "To start a new group here: clipsync setup --new-group NAME")
        return EXIT_USAGE
    host = platform.node() or "device"
    device_id = clean_device_id(args.id or host)
    bind = args.bind or tailscale_ip() or "127.0.0.1"
    if args.dry_run:
        say(f"would start group {args.new_group!r} with this device as {device_id!r}, "
            f"listening on {bind}:{args.port or DEFAULT_PORT}")
        say(f"would write {config} and its token and key files (mode 0600)")
        return EXIT_OK
    grant = {
        "group": clean_device_id(args.new_group), "device_id": device_id,
        "token": secrets.token_urlsafe(32), "e2e_key": Fernet.generate_key().decode("ascii"),
        "peers": [], "relay": None,
    }
    write_member_config(config, grant, name=args.name or host, kind="laptop", bind=bind,
                        port=args.port or DEFAULT_PORT, will_hub=True, state_dir=args.state_dir)
    Identity.load(Path(args.state_dir).expanduser() if args.state_dir else default_state_dir())
    say(f"Started group {grant['group']!r} with this device ({device_id}). Config: {config}")
    if bind == "127.0.0.1":
        say("Note: listening on loopback only, so other devices cannot reach it. "
            "Install Tailscale, or set bind in the config to this device's LAN address.")
    if args.no_service or not has_desktop():
        say(f"Start it with: clipsync --config {config}")
        return EXIT_OK
    return install_user_unit(config, args.unit_name, dry_run=False, say=say)


# -- clipsync doctor ----------------------------------------------------------------


def doctor_checks(config: Path, socket: Path | None, unit_name: str) -> list[dict[str, str]]:
    """Each problem with its fix. Never a secret: paths, names and states only."""
    from .clipboard import backend_unavailable_reason, resolve_clipboard_backend
    from .config import ConfigError, load_config
    from .control import EXIT_OK as CONTROL_OK
    from .control import request

    found: list[dict[str, str]] = []

    def problem(what: str, fix: str) -> None:
        found.append({"problem": what, "fix": fix})

    if sys.version_info < (3, 11):
        problem(f"Python {platform.python_version()} is too old", "install Python 3.11 or newer")
    for module in ("cryptography", "websockets"):
        try:
            __import__(module)
        except ImportError:
            problem(f"the Python package {module} is missing", "run scripts/install.sh again")
    cfg = None
    if not config.exists():
        problem(f"no config at {config}", "run 'clipsync join' (or 'clipsync setup --new-group NAME')")
    else:
        mode = config.stat().st_mode & 0o777
        if mode & 0o077:
            problem(f"{config} is readable by others (mode {mode:o})", f"chmod 600 {config}")
        for sibling in (config.with_name(config.stem + ".token"), config.with_name(config.stem + ".key")):
            if sibling.exists() and sibling.stat().st_mode & 0o077:
                problem(f"{sibling} is readable by others", f"chmod 600 {sibling}")
        try:
            cfg = load_config(config)
        except ConfigError as exc:
            problem(f"the config does not load: {exc}", f"fix {config}, or move it away and run 'clipsync join'")
    if cfg is not None and cfg.role != "relay":
        if cfg.clipboard_backend_explicit and cfg.clipboard_backend != "auto":
            reason = backend_unavailable_reason(cfg.clipboard_backend)
            if reason:
                problem(f"clipboard: {reason}", "install it with scripts/install.sh, or log in to a desktop")
        else:
            try:
                resolve_clipboard_backend()
            except Exception as exc:  # noqa: BLE001
                problem(f"no clipboard tool works here: {exc}",
                        "sudo apt install xclip wl-clipboard (scripts/install.sh does this)")
        if cfg.bind in ("0.0.0.0", "::"):
            problem("bind is every interface: the token would be readable on any network (B4)",
                    "set bind to the Tailscale address or 127.0.0.1")
        code, text = request("status", socket)
        if code != CONTROL_OK:
            problem(f"the daemon is not answering ({text})",
                    f"systemctl --user status {unit_name}; journalctl --user -u {unit_name} -n 50")
        else:
            try:
                status = json.loads(text)
            except ValueError:
                status = {}
            listed, why = request("group list", socket)
            if listed != CONTROL_OK and "removed" in why:
                problem("this device was removed from the group", "clipsync join --again")
            elif not status.get("connected"):
                problem("the daemon runs but has no hub",
                        "check that another device of the group (or the box) is on; "
                        "'clipsync status' shows what it knows")
    return found


def _doctor(args: argparse.Namespace, say: Callable[[str], None]) -> int:
    config = Path(args.config).expanduser()
    sock = Path(args.socket) if args.socket else None
    found = doctor_checks(config, sock, args.unit_name)
    if args.json:
        say(json.dumps({"ok": not found, "problems": found}, separators=(",", ":")))
    elif not found:
        say("All good: config, clipboard and daemon.")
    else:
        for item in found:
            say(f"PROBLEM: {item['problem']}")
            say(f"    fix: {item['fix']}")
    return EXIT_OK if not found else EXIT_FAIL


# -- entry point --------------------------------------------------------------------


def _parser(command: str) -> argparse.ArgumentParser:
    descriptions = {
        "join": "Join an existing group: shows a code that a device of the group approves.",
        "approve": "Let a waiting device join: type the code it shows.",
        "setup": "Start a new group on this device (the first device only).",
        "devices": "List the devices of the group.",
        "revoke": "Remove a device from the group and give the others a new key.",
        "doctor": "Check this device's setup; print each problem with its fix.",
    }
    parser = argparse.ArgumentParser(prog=f"clipsync {command}", description=descriptions[command])
    if command in ("join", "setup", "doctor"):
        parser.add_argument("--config", default=DEFAULT_CONFIG, help=f"(default {DEFAULT_CONFIG})")
        parser.add_argument("--unit-name", default=DEFAULT_UNIT, help=f"(default {DEFAULT_UNIT})")
    if command in ("join", "setup"):
        parser.add_argument("--name", help="display name (default: the host name)")
        parser.add_argument("--id", help="device id (default: made from the host name)")
        parser.add_argument("--bind", help="listen address (default: loopback; a relay or a "
                            "first device: the Tailscale address)")
        parser.add_argument("--port", type=int, help=f"listen port (default {DEFAULT_PORT})")
        parser.add_argument("--state-dir", help="state directory (default ~/.local/state/meshcore)")
        parser.add_argument("--no-service", action="store_true", help="do not install a systemd unit")
        parser.add_argument("--dry-run", action="store_true", help="say what would be done, do nothing")
    if command == "join":
        parser.add_argument("--hub", action="append", metavar="HOST[:PORT]",
                            help="a device of the group or the box to ask (repeatable)")
        parser.add_argument("--relay", action="store_true", help="join as a headless relay (box)")
        parser.add_argument("--again", action="store_true",
                            help="join again after a removal; the old config is kept aside")
        parser.add_argument("--kind", choices=["laptop", "phone", "tablet", "other"])
        parser.add_argument("--no-tailscale", action="store_true",
                            help="do not ask the devices of this tailnet")
    if command == "setup":
        parser.add_argument("--new-group", metavar="NAME", help="start a new group with this name")
    if command == "approve":
        parser.add_argument("code", nargs="?", help="the code (asked for when left out)")
        parser.add_argument("--device", metavar="ID", help="which waiting device (id or name)")
        parser.add_argument("--socket", help="the daemon's control socket")
    if command in ("doctor", "devices"):
        parser.add_argument("--socket", help="the daemon's control socket")
        parser.add_argument("--json", action="store_true", help="print JSON")
    if command == "revoke":
        parser.add_argument("device", metavar="DEVICE", help="its id or name (see clipsync devices)")
        parser.add_argument("--yes", action="store_true", help="do not ask")
        parser.add_argument("--socket", help="the daemon's control socket")
    return parser


def run_setup(argv: Sequence[str], *, say: Callable[[str], None] | None = None) -> int:
    command = argv[0]
    out = say or (lambda text: print(text, flush=True))
    try:
        args = _parser(command).parse_args(list(argv[1:]))
    except SystemExit as exc:
        return EXIT_OK if exc.code in (0, None) else EXIT_USAGE
    handler = {"join": _join, "approve": _approve, "setup": _setup, "doctor": _doctor,
               "devices": _devices, "revoke": _revoke}[command]
    return handler(args, out)
