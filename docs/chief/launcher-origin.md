# Launcher origin

app-launcher tags every usage event and session open with an origin (its `docs/usage-origins.md`), and a caller with no browser that sends no `X-Launcher-Origin` header is counted as `unknown`. Every launcher call fleet-config makes goes through `launcher_scheme.request` in `skills/_lib/chief/launcher_scheme.py`, which sends the header; that module also owns the header name, the four values app-launcher accepts from a script (`chief`, `lane`, `job`, `test`; `owner` cannot be declared) and the rule for choosing one.

## Which origin a call sends

1. `FLEET_LAUNCHER_ORIGIN`, when set to one of the four values. A hook that spawns a helper sets it for the child, and a test sets `test`. Anything else, `owner` included, is ignored.
2. `job`, when the process runs in a launcher Job (`APP_LAUNCHER_JOB_ID`) with no session of its own (`APP_LAUNCHER_SESSION_ID`). A scheduled run reaches the launcher through whichever helper it calls, so the environment says what it is.
3. The calling helper's own default, passed as `origin=`:

| Caller | Default |
| --- | --- |
| `chief_ops.py` and everything under `skills/_lib/chief/` | `chief` |
| `send_file.py`, the dead-code entry inventory | `lane` |
| `stall_probe.py` | `job` |

`hooks/notify_on_idle.py` runs in the idle worker's own session, so its `chief_ops.py` lookup sets `FLEET_LAUNCHER_ORIGIN=lane` for the child.

app-launcher groups `chief` and `lane` into one tab, so a chief verb run from a lane (or the reverse) lands in the same figures. A new launcher caller passes its own default to `launcher_scheme.request`, never a literal header.

`tests/unit/chief_ops/test_launcher_origin.py` asserts the header each caller puts on the wire.
