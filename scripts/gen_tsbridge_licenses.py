#!/usr/bin/env python3
"""Write the licence texts of everything linked into libgojni.so into the app's assets.

    GOMODCACHE=... python3 scripts/gen_tsbridge_licenses.py

Run after changing android/tsbridge/go.mod or build_tags.txt. Fails if a module has no
licence file, so nothing ships unattributed.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "android" / "tsbridge"
OUT = ROOT / "android" / "app" / "src" / "main" / "assets" / "third_party_licenses.txt"
NAMES = ("LICENSE", "LICENCE", "COPYING", "NOTICE", "PATENTS")


def go(*args: str, **env: str) -> str:
    """Run ``go`` in the tsbridge folder and return its output."""
    return subprocess.run(
        ["go", *args], cwd=BRIDGE, env={**os.environ, **env}, check=True, capture_output=True, text=True
    ).stdout


def licence_files(folder: Path) -> list[Path]:
    """The licence and notice files in a module folder."""
    return sorted(p for p in folder.iterdir() if p.is_file() and p.name.upper().startswith(NAMES))


def main() -> int:
    """Write the third-party licence file for the tsbridge Go modules."""
    tags = (BRIDGE / "build_tags.txt").read_text().strip()
    listing = go(
        "list", "-deps", "-tags", tags, "-f", "{{with .Module}}{{.Path}}\t{{.Version}}\t{{.Dir}}{{end}}",
        ".", "golang.org/x/mobile/bind/java",  # gomobile's runtime
        GOOS="android", GOARCH="arm64", CGO_ENABLED="1",
    )
    modules = sorted({tuple(line.split("\t")) for line in listing.splitlines() if line.count("\t") == 2})
    modules = [m for m in modules if m[0] != "clipsync/tsbridge"]
    modules.insert(0, ("The Go standard library and runtime", go("env", "GOVERSION").strip(), go("env", "GOROOT").strip()))

    parts = ["Licences of the software inside libgojni.so (the built-in Tailscale).\n"]
    missing = []
    for path, version, folder in modules:
        files = licence_files(Path(folder))
        if not any(f.name.upper().startswith(("LICENSE", "LICENCE", "COPYING")) for f in files):
            missing.append(path)
            continue
        parts.append(f"\n{'=' * 78}\n{path} {version}\n{'=' * 78}\n")
        for f in files:
            parts.append(f"\n--- {f.name} ---\n{f.read_text(errors='replace').rstrip()}\n")
    if missing:
        print("no licence file in: " + ", ".join(missing), file=sys.stderr)
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(parts))
    print(f"{len(modules)} entries, {OUT.stat().st_size} bytes -> {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
