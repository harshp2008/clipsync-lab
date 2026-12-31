# Reading the incoming feed (for Win11Clip and other readers)

**Status (2026-12-31):** on branch `clipsync-incoming-status` (draft PR, on top of `main` after the
easy-setup merge), not installed anywhere. The feed itself is specified in
[`incoming-status-feed.md`](incoming-status-feed.md) (feed version 1); this page is the practical
guide: how to connect, what to do with each line, and the three tools to develop against.
Record: [`../experiments/2026-12-31-incoming-status.md`](../experiments/2026-12-31-incoming-status.md).

## 1. In one paragraph

Open the clipsync control socket, send `subscribe`, read JSON lines. The first line is a
snapshot; if its `features.incoming` is 1 or more, `incoming` lines follow, one each time a clip
on its way to this laptop starts or changes state. Draw a placeholder per `id`, sorted by the
sender's `order`; when the entry `arrived`, the item is on the laptop's clipboard and your own
clipboard watch gets it as usual: put it in that placeholder's place. `failed` and `timed_out`
are dismissable failed tiles. Nothing on the feed carries clip content.

## 2. Connect

| Step | What |
|---|---|
| Socket | `$CLIPSYNC_CONTROL_SOCKET`, else `$XDG_RUNTIME_DIR/clipsync/control.sock` (unix stream socket, 0600 in a 0700 directory; other users are refused with `SO_PEERCRED`) |
| Ask | write `subscribe\n` |
| Read | UTF-8 JSON, one object per line. A first line that starts with a digit is an error reply (`4 message`): the daemon is too old or refused |
| Check | the snapshot's `features.incoming` (int). Absent: an old daemon, show no placeholders |
| Limit | at most 16 subscribers per daemon; keep one stream open, not one per window |

`clipsync status` gives the same snapshot once, without the stream.

## 3. The lines you care about

* **`snapshot`** (first line): `session` (new on every daemon start), `incoming` (entries still on
  their way, and those that ended in the last 60 s, at most 64), `devices` (names, kinds, colours).
* **`incoming`**: one entry. Fields that matter for a tile:

| Field | Use it for |
|---|---|
| `id` | the tile's key. Stable across resends, hub changes and clipsync restarts. Opaque: do not parse |
| `order` `[wall_ms, counter]` and `from.id` | sorting: `[order[0], order[1], from.id]` |
| `from.name`, `from.kind`, `from.color` | "From Tablet" (fall back to `from.id`) |
| `kind` | `image`, `text`, `file` or `unknown` (corrected at `writing`) |
| `state` | below |
| `wire_bytes`, `size` | "8.4 MB"; `size` (the item's own) is known from `writing` on |
| `reason` | on `failed` and `timed_out` |
| `late` | an `arrived` after a `timed_out` |
| `written` | on `arrived`: `false` means the clipboard already held this clip (a resend, or the hub's replay after a restart): **no clipboard change will come**, so end the tile without waiting for one |
| `progress` | always `null` in v1 (whole WebSocket messages; see the spec section 9). Show the phase, not a percentage |

* **`lagged`**: you fell 256 events behind. Reconnect at once for a fresh snapshot.
* Anything else (`roster`, `flow`, `hub`, `rules`): ignore it unless you use it already.

## 4. States, and what a tile does

| `state` | Tile |
|---|---|
| `sending` | placeholder, "From Tablet" (the sender is uploading) |
| `forwarding` | same (the hub is sending it to this laptop) |
| `writing` | same (clipsync is putting it on the clipboard) |
| `arrived` | the real item takes the tile's place, in place (its clipboard time does not move it) |
| `failed` | failed tile with the reason, dismissable. Final |
| `timed_out` | failed tile, dismissable; **comes back to life** if the same `id` moves again |
| anything else | treat as in progress (a later minor version may add states) |

Rules: a state never goes back; `arrived` and `failed` are final; any state may be skipped (a
short text often goes straight to `arrived`; a clip from an old phone starts at `forwarding`); the
first line you see for an id can be any state. Lines for different ids come in the order the
daemon learns things, not the sender's order: **sort**.

Reasons on `failed`: `superseded` (a newer clip won; with two senders the older one can end like
this, open question O17), `rejected` (the hub refused it), `too_large`, `undecryptable`, `invalid`,
`write_failed` (the clipboard write failed after about 31 s of retries), `receive_off`, `paused`.
On `timed_out`: `no_frame`; a reader adds `clipsync_restarted` itself (section 5). Show an unknown
reason as a plain failure.

## 5. When clipsync goes away or restarts

* The stream ends (EOF). Keep the tiles as they are and reconnect: every 0.25 s for 5 s, then with
  back-off 1, 2, 4 ... 30 s, one log line per change of state.
* Back within 5 s with the **same** `session`: tiles in progress that the snapshot does not list
  are gone (drop them).
* Back with a **new** `session` (clipsync restarted), or not back within 5 s: tiles in progress
  that the snapshot does not list end `timed_out` with reason `clipsync_restarted`. The restarted
  daemon gets the clip again from the hub under the **same id**, so its tile comes back to life
  and arrives (`late`). Seen in the live check: `sending`, `timed_out`, `forwarding`, `writing`,
  `arrived`.
* clipsync not installed or not running: no socket, no tiles, no error spam.

## 6. Matching the arrived item to its tile

clipsync writes the clip to the laptop clipboard; Win11Clip's own clipboard watch picks it up.
Put that item in the tile of the most recent `arrived` (with `written` true) of the same `kind`
received within 3 s before or after the clipboard change; otherwise it is an ordinary new item.
A user copy in that window can land in the wrong slot, never get lost (spec section 7; a stronger
match is open question O18). Placeholders are never saved to history.

## 7. Develop against it

Three tools, from the clipsync-lab checkout (Python 3.12, nothing to install):

| Tool | What it gives you | Run |
|---|---|---|
| `clipsync incoming` | prints the feed as tiles, one line per change, using exactly the rules above (`clipsync/incoming_reader.py`, the reference reader). `--json` for one JSON line per change (`change`, `tile`, `tiles` = ids in display order), `--once` for the snapshot only, `--no-reconnect` | `python3 -m clipsync.cli incoming --socket PATH` (or `scripts/clipsync-cli incoming`) |
| `scripts/fake_incoming_feed.py` | a fake control socket that replays scripted scenarios: `one`, `three` (finishing 2, 1, 3), `big`, `failed` (every reason), `timeout` (then late), `two` (two senders), `restart` (EOF, new session, the same id arrives), `old` (no feed). No network, no clipsync | `python3 scripts/fake_incoming_feed.py --socket /tmp/x/control.sock --scenario three` |
| `scripts/incoming_feed_live_check.py` | real daemons as separate processes (relay, laptop, tablet, phone) in a sandbox, file clipboards, slowable uploads. Runs seven checked cases, or with `--serve` keeps the group up and prints the laptop's socket and the senders' clipboard files: copy on the tablet by replacing its file with an image | `python3 scripts/incoming_feed_live_check.py --serve --rate 1000000` |

Example of `clipsync incoming` against `--serve` (a 600 kB image from the tablet at 0.5 MB/s):

```
16:49:33.852  -- connected, session M40TZKyiDv
16:49:33.887  new        1798715973845.0.tablet  Tablet  image  sending  1.1 MB on the wire
              tiles: 1. Tablet text arrived | 2. Phone text arrived | 3. Tablet image sending
16:49:35.997  forwarding 1798715973845.0.tablet  Tablet  image  forwarding  1.1 MB on the wire
16:49:36.052  writing    1798715973845.0.tablet  Tablet  image  writing  1.1 MB on the wire
16:49:36.085  arrived    1798715973845.0.tablet  Tablet  image  arrived  600 kB
```

Never point any of them at the live daemon's socket for writing tests: they only read, but the
live check and the fake feed make their own sockets in their own directories, which is what tests
should use.

## 8. Timings measured (2026-12-31, loopback, the live check)

| Case | Tile shown after the copy | Item arrived after the copy |
|---|---|---|
| 2 MB image (3.6 MB on the wire, upload slowed to 4 MB/s) | median 0.11 s (0.09 to 0.13) | about 1.1 s |
| 15 MB image (26.7 MB on the wire, upload slowed to 4 MB/s) | median 0.53 s (0.45 to 0.57, one outlier at 3.18 s) | median 8.05 s |

Six runs each, under the work-queue QUIET file, load average 4 to 5 (details in the record). The senders
poll their clipboard every 0.05 s in the check; a real laptop polls every 0.5 s, which adds up to that.

On a real phone link the upload is the slow part; the 2026-12-30 run measured a 5.9 MB phone image
showing its tile 0.64 s (median) after the copy and arriving 1.69 s after.
