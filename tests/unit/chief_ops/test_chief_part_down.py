"""A launcher part that stayed down goes through the chief mailbox as `kind=part-down` (fleet-config#2469).

Drives the real `chief_ops.py` reader (`inbox`, `ack`) against a temp inbox and
pins docs/chief-mailbox.md's "Part events" rules: the head line names the part and
when it went down, the reason line follows, the `owner runs:` line appears only when
the event carries a `recover` command, a missing field reads `-` rather than
rejecting the event, the event is counted as pending by file name and claimed and
acked like every kind, and worker lines render unchanged beside it. Nothing touches
the real `chief-inbox` or a live launcher: the events are synthetic files.

Run: this repo's `.venv` Python on `tests/unit/chief_ops/test_chief_part_down.py` (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from _mailbox_support import publish, run_cli, stamp  # noqa: E402
from _suite import _h, check, co  # noqa: E402,F401
from throwaway_dir import remove_dir  # noqa: E402

HOST_ID = "1a2b3c4d5e6f47586978a9b0c1d2e3f4"
PLUGIN_ID = "2b3c4d5e6f7058697a89b0c1d2e3f405"
BARE_ID = "3c4d5e6f708169708b9ac1d2e3f40516"
V2_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
FIRST_SEEN = "2026-12-17T08:00:00Z"
RECOVER = "example-restart --session-host"


def part_event(event_id: str, **fields) -> dict:
    # The shape the launcher's supervisor writes: no worker, no excerpt.
    return {"v": 2, "id": event_id, "kind": "part-down", "event": "PartDown", "part": "session-host",
            "label": "Session host", "reason": "no heartbeat for 120s, automatic restart did not recover it",
            "recover": RECOVER, "first_seen": FIRST_SEEN, "launcher_sid": None, "repo": None,
            "number": None, "agent": None, "dispatch_id": None, "ts": stamp(30), **fields}


tmp = Path(tempfile.mkdtemp(prefix="chief_part_down_"))
try:
    inbox = tmp / "inbox"
    publish(inbox, f"1700000000000-{V2_ID}.json", {
        "v": 2, "id": V2_ID, "kind": "turn-end", "event": "Stop", "launcher_sid": "c1b2c3d4e5f60718",
        "repo": "fleet-config", "number": 1455, "agent": "claude", "ts": stamp(150), "dispatch_id": "d1",
        "excerpt": "Done: PR opened.", "excerpt_source": "payload"})
    publish(inbox, f"1700000000001-{HOST_ID}.json", part_event(HOST_ID))
    publish(inbox, f"1700000000002-{PLUGIN_ID}.json", part_event(
        PLUGIN_ID, part="channel-plugin:example-profile", label="Example plugin",
        reason="plugin server not listening", recover=None, first_seen="2026-12-17T08:05:00Z"))
    publish(inbox, f"1700000000003-{BARE_ID}.json", {
        "v": 2, "id": BARE_ID, "kind": "part-down", "event": "PartDown", "ts": stamp(20)})

    check(co.count_pending(inbox) == 4, "count_pending: a part-down event counts like every kind (4 of 4)")
    code, out = run_cli(inbox, "inbox")
    lines = out.rstrip("\n").splitlines()
    check(code == 0 and lines[0] == "INBOX=events n=4 reoffered=0 dropped=0",
          f"inbox: header counts all four events (exit {code}, got {lines[:1]})")

    at = lines.index(f"- part-down session-host since={FIRST_SEEN} kind=part-down id={HOST_ID} dispatch=-")
    check(lines[at + 1] == "  reason: no heartbeat for 120s, automatic restart did not recover it",
          f"inbox: the reason line follows the head (got {lines[at + 1]!r})")
    check(lines[at + 2] == f"  owner runs: {RECOVER}",
          f"inbox: the recover command renders as an owner line (got {lines[at + 2]!r})")

    plugin = lines.index(f"- part-down channel-plugin:example-profile since=2026-12-17T08:05:00Z "
                         f"kind=part-down id={PLUGIN_ID} dispatch=-")
    check(lines[plugin + 1] == "  reason: plugin server not listening"
          and not lines[plugin + 2].startswith("  owner runs:"),
          "inbox: a null recover leaves the owner line out")

    bare = lines.index(f"- part-down - since=- kind=part-down id={BARE_ID} dispatch=-")
    check(lines[bare + 1] == "  reason: -" and not lines[bare + 2].startswith("  owner runs:"),
          "inbox: missing fields read '-' and the event is still delivered")
    check(f"- fleet-config#1455: turn ended (claude) sid=c1b2c3d4 age=2m kind=turn-end id={V2_ID} dispatch=d1" in lines,
          "inbox: a v2 turn-end line is unchanged beside it")

    ack_line = next(line for line in lines if line.startswith("ACK="))
    ids = ack_line.split()[2:]
    check(sorted(ids) == sorted([V2_ID, HOST_ID, PLUGIN_ID, BARE_ID]),
          f"inbox: every event id is on the ACK line (got {ids})")
    code, out = run_cli(inbox, "ack", *ids)
    check(code == 0 and f"ACKED={len(ids)}" in out, f"ack: a part-down id retires like any other (exit {code}, {out.strip()!r})")
    check(co.count_pending(inbox) == 0, "count_pending: nothing pending once everything is acked")
finally:
    remove_dir(tmp)

_h.report_and_exit("test_chief_part_down")
