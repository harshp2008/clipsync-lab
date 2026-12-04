# Run record: P0 websockets + default ports (2026-12-04)

| Field | Value |
|---|---|
| Date | 2026-12-04 |
| Start / end | 15:22:27 / about 15:50 +05:30 |
| Model | Claude Sonnet 5.5 (`claude-sonnet-5-5`), effort medium |
| Prompt | CC-clipsync-p0-websockets-and-ports |
| Branch | `fix/p0-websockets-and-ports` from `diag/clipsync-audit-2026-12-04` @ `a21c096`. Not merged, not pushed |
| Commits | `097f8c7` websockets compat, `fc19b5c` L8, `64ceeb0` ports, then the docs commit holding this file |
| Env A (laptop) | Python 3.12.3, websockets 10.4, cryptography 41.0.7 |
| Env B (box-like) | Python 3.13.17, websockets 15.0.1, cryptography 43.0.0, pytest 9.2.0; the previous run's venv `/tmp/w11c-sandbox.yhLvNh/venv313`, reused |

## What changed

* websockets: all version differences are in one block in `meshcore/link.py`
  (`ws_connect`, `ws_serve`, `ws_auth_header`, `ws_is_open`, `ws_is_closed`);
  `hub.py` imports it. No new module, because the frozen A10/G7 tests allow websockets
  imports only in `hub.py` and `link.py`. websockets >= 15 gets `proxy=None` so proxy
  environment variables never reroute the hub connection.
* `getattr(ws, "closed", False)` in the hub would have been silently always False on the
  new API; replaced with `ws_is_closed`.
* `pyproject.toml`: `websockets>=10.4,<16`.
* Ports: hub and legacy relay TCP 8765 -> **48765**, discovery UDP 8766 -> **48766**, in
  code, `scripts/lan_check.py`, README, examples, design docs, `android-side.md`,
  NEEDS_HUMAN H15. Example member ports (two roles on one host): laptop 48767, phone
  placeholder 48768. `deploy/` has no port numbers, so it is unchanged. Historical
  records (orchestrator PLAN/REPORT/DECISIONS, earlier experiment files) are unchanged.
* `ss -ltnup` on the laptop before the change: nothing on 48765-48768. 8765 is
  `mcpproxyd`; tailscaled also holds 8766 on the laptop's tailnet address.

## Test edits (all of them)

| File | Edit | Why |
|---|---|---|
| `tests/acceptance/test_clipsync_on_meshcore.py` (frozen) | line 202: default port assert 8765 -> 48765 | default changed. Line 263 asserts an explicit TOML `port = 8765` and is unchanged |
| `tests/acceptance/test_daemon_acceptance.py` (frozen) | `RelayConfig` default assert -> 48765 | default changed |
| `tests/acceptance/test_meshcore_lan.py` (frozen) | L8: `dataclasses.replace(config, port=0)` plus the import | node bound the default port (B3) |
| `tests/test_relay_cli.py` | default assert -> 48765 | default changed |
| `tests/test_meshcore_phase2a_units.py` | default assert -> 48765 | default changed |
| `tests/test_relay_server.py` | version-aware `_connect` / `_status` helpers, open/closed checks via the compat helpers | used 10.x-only client API. Not a port change; not an acceptance file |

## Results (exact)

| Run | Result |
|---|---|
| Env A, first run after the change | 419 passed, 2 failed (67.27 s): my wrong edit of line 263 above, and G7 which re-runs it. Reverted |
| Env A, next run | **421 passed**, 84.33 s |
| Env A, `-v` final | **420 passed, 1 failed**, 59.99 s: L5, `Errno 98` on random port 42525 (B7) |
| Env A, `-v` repeat | **421 passed**, 60.61 s |
| Env A, `-q` repeat | **421 passed**, 59.29 s |
| Env A, TCP 48765 + UDP 48766 occupied, first try | **hung, killed at 450 s** (B8) |
| Env A, ports occupied, 4 later runs | **421 passed** each: 58.96, 66.61, 59.83, 60.06 s |
| Env B, first | **421 passed**, 117.31 s |
| Env B, final | **421 passed**, 1 warning, 87.57 s (deprecated `ConnectionClosed.code` in `test_relay_server.py`) |
| Smoke, env A (1 run) | **PASS** 1.96 s (wall 2.00), TEXT-RETRY 0 at 0.33 s, FAILOVER-RETRY 0 at 1.80 s |
| Smoke, env B (1 run) | **PASS** 2.79 s (wall 2.97), TEXT-RETRY 0 at 1.17 s, FAILOVER-RETRY 0 at 2.67 s |

G7 passes with no special handling. After the last test edits (import order only) the
suites above that are marked final or repeat were run again; smoke ran before that
cosmetic edit.

## Bugs found

* B7 (low, older than this run): `free_port()` in the acceptance tests closes the socket
  before the node binds it, so another socket can take the port. Seen once (L5). Not
  fixed: frozen test, and not a port number.
* B8 (unknown): one full-suite run (env A, `-q`, default ports occupied) did not finish
  within 450 s. No stack was captured. Not reproduced in the later runs, which used `-v`
  with `faulthandler_timeout`. Cause unknown; it may or may not involve this change.

## Not done / not verified

* The TV box itself and any two-machine sync: not touched.
* websockets 11-14 are inside the declared range but were not run.
* The roadmap's port-in-use preflight (not in this prompt) and stale NEEDS_HUMAN items.
* Any existing local config with an explicit `port = 8765` still uses 8765.

## Notes

* The shell command guard (dcg) refused two commands (inline code via a variable
  interpreter; redirect to a variable path). Replaced with literal commands.
* No real clipboard, TV box, phone, tablet or gateway was touched. Nothing installed.

## Revert

```bash
git checkout diag/clipsync-audit-2026-12-04
```

```bash
git branch -D fix/p0-websockets-and-ports
```

Single commits: `git revert 64ceeb0` (ports), `git revert fc19b5c` (L8),
`git revert 097f8c7` (websockets).
