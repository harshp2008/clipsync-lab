"""Every file and name that docs/security.md cites still exists.

It cannot judge whether a sentence is still true; it stops a renamed function or test from
leaving a dead reference behind.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID = "android/app/src/{}/java/app/clipsync/android/"
PREFIXES = {"app/": ANDROID.format("main"), "apptest/": ANDROID.format("test")}
# A backtick span that is a path to a source, config or doc file, with an optional ::name.
REFERENCE = re.compile(r"`([\w./-]+/[\w.-]+\.(?:py|kt|go|sh|xml|service|md))(?:::(\w+))?`")


def references() -> list[tuple[str, str]]:
    return REFERENCE.findall((ROOT / "docs/security.md").read_text(encoding="utf-8"))


def expand(path: str) -> Path:
    for short, long in PREFIXES.items():
        if path.startswith(short):
            return ROOT / (long + path[len(short):])
    return ROOT / path


def test_the_page_cites_something() -> None:
    cited = references()
    assert len(cited) > 60
    assert any(name.startswith("test_") for _, name in cited)


def test_every_cited_file_and_name_exists() -> None:
    missing = []
    for path, name in references():
        file = expand(path)
        if not file.is_file():
            missing.append(path)
        elif name and not re.search(
            # a definition, not just a mention
            rf"(?:\bdef|\bclass|\bfun|\bfunc(?: \([^)]*\))?|\bobject)\s+{name}\b|^{name}(?:\(\))?\s*(?:[:=]|\{{)",
            file.read_text(encoding="utf-8"),
            re.MULTILINE,
        ):
            missing.append(f"{path}::{name}")
    assert not missing, missing
