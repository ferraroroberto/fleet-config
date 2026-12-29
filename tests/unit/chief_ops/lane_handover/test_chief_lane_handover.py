"""A session the owner hands to the chief, or takes back, goes through the mailbox.

Drives the real `chief_ops.py` reader (`inbox`) against a temp inbox and pins
docs/chief-mailbox.md's "Lane handover events" rules: the head line names the issue
and the full session id, a missing field reads `-`, and the events are counted,
claimed and acked like every kind. Nothing touches the real `chief-inbox`.

Run: this repo's `.venv` Python on `tests/unit/chief_ops/lane_handover/test_chief_lane_handover.py` (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

# The chief_ops suites' shared preamble lives one folder up.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _mailbox_support import publish, run_cli, stamp  # noqa: E402
from _suite import _h, check, co  # noqa: E402,F401
from throwaway_dir import remove_dir  # noqa: E402

HANDED_ID = "5f6071829304a5b6c7d8e9fa0b1c2d3e"
RELEASED_ID = "60718293a4b5c6d7e8f90a1b2c3d4e5f"
BARE_ID = "718293a4b5c6d7e8f90a1b2c3d4e5f60"
SID = "d1b2c3d4e5f60718293a4b5c"


def lane_event(event_id: str, kind: str, name: str, **fields) -> dict:
    return {"v": 2, "id": event_id, "kind": kind, "event": name, "launcher_sid": SID,
            "repo": "example-app", "number": 58, "agent": "claude", "dispatch_id": None,
            "ts": stamp(30), **fields}


tmp = Path(tempfile.mkdtemp(prefix="chief_lane_handover_"))
try:
    inbox = tmp / "inbox"
    publish(inbox, f"1700000000000-{HANDED_ID}.json", lane_event(HANDED_ID, "lane-handed", "LaneHanded"))
    publish(inbox, f"1700000000001-{RELEASED_ID}.json",
            lane_event(RELEASED_ID, "lane-released", "LaneReleased", dispatch_id="d1"))
    publish(inbox, f"1700000000002-{BARE_ID}.json",
            {"v": 2, "id": BARE_ID, "kind": "lane-released", "launcher_sid": SID, "ts": stamp(20)})
    check(co.count_pending(inbox) == 3, "count_pending: lane handover events count like every kind")

    code, out = run_cli(inbox, "inbox")
    lines = out.rstrip("\n").splitlines()
    check(code == 0 and lines[1:4] == [
        f"- lane handed to chief example-app#58 (claude) session={SID} kind=lane-handed id={HANDED_ID} dispatch=-",
        f"- lane released from chief example-app#58 (claude) session={SID} "
        f"kind=lane-released id={RELEASED_ID} dispatch=d1",
        f"- lane released from chief -#- (-) session={SID} kind=lane-released id={BARE_ID} dispatch=-",
    ], f"inbox: one line per event, the full session id, '-' for a missing field (exit {code}, got {lines[1:5]})")

    ids = next(line for line in lines if line.startswith("ACK=")).split()[2:]
    code, out = run_cli(inbox, "ack", *ids)
    check(code == 0 and "ACKED=3" in out and co.count_pending(inbox) == 0,
          f"ack: the events retire like any other (exit {code}, {out.strip()!r})")
finally:
    remove_dir(tmp)

_h.report_and_exit("test_chief_lane_handover")
