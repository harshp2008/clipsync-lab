"""Summarise ``p2p_bench`` results (JSON lines) as Markdown tables.

    python -m tests.netlab.p2p_summary results.jsonl [more.jsonl ...]

Per profile, payload and member count: median time until the **last** receiver has the clip
(the user's "it's everywhere"), median until the first, effective throughput (bytes delivered to
all receivers / time to the last), and CPU seconds per clip of the sender, the hub and one
receiver (median over the clips).
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from typing import Any, Iterable

ORDER = {"relay": 0, "member-hub": 1, "p2p": 2}


def load(paths: Iterable[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in paths:
        with open(path) as fh:
            rows.extend(json.loads(line) for line in fh if line.strip())
    return rows


def _ms(s: float) -> str:
    return f"{s * 1000:,.0f}" if s >= 0.1 else f"{s * 1000:.1f}"


def summarise(rows: list[dict[str, Any]]) -> str:
    groups: dict[tuple[str, str, int, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[(r["profile"], r["payload"], r["members"], r["topology"])].append(r)
    out: list[str] = []
    profiles = sorted({k[0] for k in groups})
    for prof in profiles:
        payloads = sorted({k[1] for k in groups if k[0] == prof}, key=lambda p: (p != "text", p))
        for pay in payloads:
            out.append(f"\n#### {prof}, {pay}\n")
            out.append("| members | topology | clips | frame | last receiver ms | first ms | "
                       "throughput MB/s | CPU s sender | CPU s hub | CPU s receiver | same bytes |")
            out.append("|---|---|---|---|---|---|---|---|---|---|---|")
            keys = sorted((k for k in groups if k[0] == prof and k[1] == pay),
                          key=lambda k: (k[2], ORDER.get(k[3], 9)))
            for key in keys:
                rs = groups[key]
                n, topo = key[2], key[3]
                last = statistics.median(r["lat_last"] for r in rs)
                first = statistics.median(r["lat_first"] for r in rs)
                frame = rs[0]["frame_bytes"]
                thr = frame * (n - 1) / last / 1e6
                sender = "m0"
                hub = rs[0].get("hub")
                recv = next((m for m in rs[0]["lat"] if m != hub), None)
                cpu_s = statistics.median(r["cpu"][sender] for r in rs)
                cpu_h = statistics.median(r["cpu"][hub] for r in rs) if hub else None
                cpu_r = statistics.median(r["cpu"][recv] for r in rs) if recv else None
                same = all(r["identical"] for r in rs) and not any(r["dups"] for r in rs)
                frame_s = f"{frame / 1e6:.2f} MB" if frame > 10_000 else f"{frame} B"
                out.append(
                    f"| {n} | {topo} | {len(rs)} | {frame_s} | {_ms(last)} | {_ms(first)} | "
                    f"{thr:.2f} | {cpu_s:.3f} | {'-' if cpu_h is None else f'{cpu_h:.3f}'} | "
                    f"{'-' if cpu_r is None else f'{cpu_r:.3f}'} | {'yes' if same else 'NO'} |"
                )
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    paths = list(sys.argv[1:] if argv is None else argv)
    if not paths:
        print(__doc__)
        return 2
    sys.stdout.write(summarise(load(paths)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
