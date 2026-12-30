#!/usr/bin/env python3
"""B71 on a real Android: the helper mode changes only when the user picks it.

Drives the app's main screen on an EMULATOR (it uninstalls the app, so it refuses anything else) and reads the
stored mode back with run-as. With --old-apk (a build from before the fix) it also checks the two upgrades: a
phone the bug had moved, and a phone really set up with the Shizuku app (a code-less stand-in package).

    python3 scripts/android_helper_mode_check.py NEW.apk [--old-apk OLD.apk] [--serial emulator-5554] [--shots DIR]

ADB may name another adb command (for example a wrapper that enters the emulator's network namespace).
ANDROID_HOME is needed with --old-apk, to build the stand-in.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

APP = "app.clipsync.android"
SHIZUKU = "moe.shizuku.privileged.api"
BUILT_IN = "Built-in helper"
OLD_WAY = "Shizuku app (the old way)"


def bounds(node: ET.Element) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = map(int, re.findall(r"\d+", node.get("bounds")))
    return x1, y1, x2, y2


class Device:
    def __init__(self, serial: str):
        self.cmd = shlex.split(os.environ.get("ADB", "adb")) + ["-s", serial]
        if not serial.startswith("emulator-") or self.shell("getprop", "ro.kernel.qemu").strip() != "1":
            sys.exit(f"{serial} is not an emulator: refusing (this script uninstalls {APP})")

    def run(self, *args: str, check: bool = True) -> str:
        done = subprocess.run(self.cmd + list(args), capture_output=True, text=True, timeout=300)
        if check and done.returncode:
            sys.exit(f"adb {' '.join(args)} failed: {done.stderr or done.stdout}")
        return done.stdout

    def shell(self, *args: str, check: bool = True) -> str:
        return self.run("shell", *args, check=check)

    def nodes(self) -> list[ET.Element]:
        for _ in range(5):
            self.shell("uiautomator", "dump", "/sdcard/ui.xml", check=False)
            xml = self.run("exec-out", "cat", "/sdcard/ui.xml", check=False)
            if xml.startswith("<?xml"):
                return list(ET.fromstring(xml).iter("node"))
            time.sleep(1)
        sys.exit("uiautomator gave no dump")

    def size(self) -> tuple[int, int]:
        size = re.findall(r"\d+", self.shell("wm", "size"))
        return int(size[-2]), int(size[-1])

    def swipe(self, start: int, end: int) -> None:
        x = str(self.size()[0] // 2)
        self.shell("input", "swipe", x, str(start), x, str(end), "600")
        time.sleep(0.8)

    def find(self, text: str) -> ET.Element | None:
        """The first node with this text, scrolling down and then back up if needed."""
        height = self.size()[1]
        low, high = int(height * 0.75), int(height * 0.35)
        for turn in range(15):
            if turn:
                self.swipe(*((low, high) if turn <= 7 else (high, low)))
            for node in self.nodes():
                if node.get("text") == text and bounds(node)[3] > bounds(node)[1]:
                    return node
        return None

    def tap(self, text: str) -> None:
        height = self.size()[1]
        for _ in range(3):
            node = self.find(text)
            if node is None:
                sys.exit(f"not on screen: {text}")
            x1, y1, x2, y2 = bounds(node)
            if y2 < height * 0.88:
                break
            self.swipe(int(height * 0.6), int(height * 0.4))  # it is under the navigation bar
        self.shell("input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
        time.sleep(1.5)

    def picked(self) -> str:
        """Which of the two choices the screen shows as selected."""
        if self.find(OLD_WAY) is None:
            sys.exit("the helper setting is not on screen")
        time.sleep(0.5)
        selected = []
        for node in self.nodes():
            if node.get("checked") == "true" or node.get("selected") == "true":
                texts = [n.get("text") for n in node.iter("node")]
                selected += [t for t in (BUILT_IN, OLD_WAY) if t in texts]
        if len(set(selected)) != 1:
            sys.exit(f"expected one selected helper, saw {selected}")
        return selected[0]

    def stored(self) -> bool | None:
        """The stored "use Shizuku" answer; None if nothing is stored."""
        xml = self.shell("run-as", APP, "cat", "shared_prefs/helper.xml", check=False)
        found = re.search(r'name="use_shizuku" value="(true|false)"', xml)
        return None if found is None else found.group(1) == "true"

    def open_app(self) -> None:
        self.shell("am", "force-stop", APP)
        self.shell("am", "start", "-W", "-n", f"{APP}/.MainActivity")
        time.sleep(2)

    def install_fresh(self, apk: Path) -> None:
        self.run("uninstall", APP, check=False)
        self.run("install", "-t", str(apk))
        self.shell("pm", "grant", APP, "android.permission.POST_NOTIFICATIONS", check=False)

    def update(self, apk: Path) -> None:
        self.run("install", "-t", "-r", str(apk))

    def shot(self, shots: Path | None, name: str) -> None:
        """Through the emulator console, which ignores FLAG_SECURE; the screens hold test data only."""
        if shots is None:
            return
        with tempfile.TemporaryDirectory(dir=shots) as staging:
            time.sleep(1)
            self.run("emu", "screenrecord", "screenshot", staging)
            next(Path(staging).glob("*.png")).rename(shots / f"{name}.png")


def shizuku_stand_in(work: Path) -> Path:
    """An installable APK with the Shizuku app's package name and no code."""
    home = Path(os.environ["ANDROID_HOME"])
    tools = sorted((home / "build-tools").iterdir())[-1]
    android_jar = sorted((home / "platforms").glob("android-3*/android.jar"))[-1]
    manifest, key, apk = work / "AndroidManifest.xml", work / "test.keystore", work / "stand-in.apk"
    manifest.write_text(
        f'<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="{SHIZUKU}">'
        '<uses-sdk android:minSdkVersion="29" android:targetSdkVersion="34"/>'
        '<application android:hasCode="false" android:label="Shizuku stand-in"/></manifest>'
    )
    for command in (
        [tools / "aapt2", "link", "-o", apk, "--manifest", manifest, "-I", android_jar],
        ["keytool", "-genkeypair", "-keystore", key, "-storepass", "throwaway", "-alias", "t", "-keyalg", "RSA",
         "-validity", "2", "-dname", "CN=throwaway"],
        [tools / "apksigner", "sign", "--ks", key, "--ks-pass", "pass:throwaway", apk],
    ):
        subprocess.run([str(c) for c in command], check=True, capture_output=True)
    return apk


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("apk", type=Path)
    parser.add_argument("--old-apk", type=Path)
    parser.add_argument("--serial", default="emulator-5554")
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    device = Device(args.serial)
    results: list[tuple[str, bool]] = []

    def check(name: str, ok: bool) -> None:
        results.append((name, ok))
        print(f"{'PASS' if ok else 'FAIL'}  {name}", flush=True)

    def mode_is(name: str, shizuku: bool) -> None:
        check(name, device.stored() is shizuku and device.picked() == (OLD_WAY if shizuku else BUILT_IN))

    device.run("uninstall", SHIZUKU, check=False)

    # Fresh install, then save without touching the mode.
    device.install_fresh(args.apk)
    device.open_app()
    mode_is("fresh install: built-in helper", False)
    check("fresh install: the set-up button is there", device.find("Set up the built-in helper") is not None)
    device.shot(args.shots, "after-fresh")
    device.tap("Save only (tiles / mom mode)")
    mode_is("after Save only: still built-in", False)
    device.open_app()
    mode_is("after Save only and a restart: still built-in", False)
    check("after Save only: the set-up button is still there", device.find("Set up the built-in helper") is not None)
    device.shot(args.shots, "after-saved")
    device.tap("Save and start background sync")
    device.open_app()
    mode_is("after Save and start: still built-in", False)

    # Switching on purpose.
    device.tap(OLD_WAY)
    mode_is("picked Shizuku: Shizuku", True)
    check("picked Shizuku: no built-in set-up button", device.find("Set up the built-in helper") is None)
    check("picked Shizuku: Allow Shizuku is there", device.find("Allow Shizuku") is not None)
    device.picked()  # scroll back to the setting for the picture
    device.shot(args.shots, "after-picked-shizuku")
    device.tap("Save only (tiles / mom mode)")
    device.open_app()
    mode_is("Shizuku kept after a save and a restart", True)
    device.tap(OLD_WAY)
    mode_is("tapping the picked one again changes nothing", True)
    device.tap(BUILT_IN)
    mode_is("picked the built-in helper: built-in", False)
    device.open_app()
    mode_is("built-in kept after a restart", False)

    # A save before any screen ever opened (scripts/phone_configure.py on a new install).
    device.install_fresh(args.apk)
    device.shell("am", "start", "-W", "-n", f"{APP}/.DebugConfigActivity", "--es", "urls", "ws://192.0.2.1:48765/",
                 "--es", "token", "test-token", "--es", "e2e_key", "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
    time.sleep(3)
    device.open_app()
    mode_is("configured over adb before first open: built-in", False)

    if args.old_apk:
        with tempfile.TemporaryDirectory(prefix="w11c-sandbox.") as work:
            device.install_fresh(args.old_apk)
            device.open_app()
            device.tap("Save only (tiles / mom mode)")
            device.open_app()
            check("old build: one save showed Shizuku (the bug)",
                  device.find("Using the old Shizuku app (start it after each reboot).") is not None)
            device.update(args.apk)
            device.open_app()
            mode_is("updated, no Shizuku app: back to the built-in helper", False)

            device.run("install", str(shizuku_stand_in(Path(work))))
            device.install_fresh(args.old_apk)
            device.open_app()
            device.tap("Save only (tiles / mom mode)")
            device.update(args.apk)
            device.open_app()
            mode_is("updated, with the Shizuku app: an old Shizuku set-up stays", True)
            device.run("uninstall", SHIZUKU)
            device.open_app()
            mode_is("Shizuku app removed later: the stored mode stays", True)

    device.run("uninstall", APP, check=False)
    failed = [name for name, ok in results if not ok]
    print(f"{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
