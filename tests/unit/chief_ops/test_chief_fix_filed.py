"""A fix the owner files from a Done card goes through the chief mailbox as `kind=fix-filed`.

Drives the real `chief_ops.py` reader (`inbox`) against a temp inbox and pins
docs/chief-mailbox.md's "Fix events" rules: the head line names the filed issue,
its title and the Done card it came from, the detail line carries the issue url,
a field the producer left out reads `-` rather than rejecting the event, the event
is counted as pending by file name and claimed and acked like every kind, and
worker lines render unchanged beside it. Nothing touches the real `chief-inbox`
or a live launcher.

Run: this repo's `.venv` Python on `tests/unit/chief_ops/test_chief_fix_filed.py` (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from _mailbox_support import publish, run_cli, stamp  # noqa: E402
from _suite import _h, check, co  # noqa: E402,F401
from throwaway_dir import remove_dir  # noqa: E402

FIX_ID = "6a7b8c9d0e1f42536475869708192a3b"
BARE_ID = "7b8c9d0e1f2a53647586970819203b4c"
TITLED_ID = "8c9d0e1f2a3b64758697081920314c5d"
V2_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"

TITLE = "Proof doubt: the restart step is not shown"
FIX_URL = "https://github.com/example-owner/example-app/issues/77"


def fix_event(event_id: str, **fields) -> dict:
    # Exactly the shape app-launcher writes: the new issue's repo/number, the Done
    # card in `source_*`, and the title only inside the excerpt line.
    return {"v": 2, "id": event_id, "kind": "fix-filed", "event": "FixFiled", "launcher_sid": None,
            "repo": "example-app", "number": 77, "url": FIX_URL, "source_repo": "example-app",
            "source_issue": 70, "source_pr": 71, "agent": None, "dispatch_id": None,
            "excerpt": f"Filed from the proof judge's doubt on example-app#70 (PR #71): {TITLE}",
            "excerpt_source": "board", "ts": stamp(30), **fields}


tmp = Path(tempfile.mkdtemp(prefix="chief_fix_filed_"))
try:
    inbox = tmp / "inbox"
    v1 = {"event": "Stop", "launcher_sid": "a1b2c3d4e5f60718", "repo": "fleet-config",
          "number": 999, "agent": "claude", "ts": stamp(150)}
    publish(inbox, "1700000000000-0a1b2c3d.json", v1)
    publish(inbox, f"1700000000001-{V2_ID}.json", {
        **v1, "launcher_sid": "c1b2c3d4e5f60718", "number": 1455, "v": 2, "id": V2_ID,
        "kind": "turn-end", "dispatch_id": "d1", "excerpt": "Done: PR opened.", "excerpt_source": "payload"})
    publish(inbox, f"1700000000002-{FIX_ID}.json", fix_event(FIX_ID))
    publish(inbox, f"1700000000003-{BARE_ID}.json", {
        "v": 2, "id": BARE_ID, "kind": "fix-filed", "event": "FixFiled", "repo": "example-app",
        "number": 78, "ts": stamp(20)})
    publish(inbox, f"1700000000004-{TITLED_ID}.json", fix_event(TITLED_ID, number=79, title="Own title field"))

    check(co.count_pending(inbox) == 5, "count_pending: a fix-filed event counts like every kind (5 of 5 pending)")

    code, out = run_cli(inbox, "inbox")
    lines = out.rstrip("\n").splitlines()
    check(code == 0 and lines[0] == "INBOX=events n=5 reoffered=0 dropped=0",
          f"inbox: header counts all five events (exit {code}, got {lines[:1]})")

    head = (f"- fix filed example-app#77 from example-app#70 (PR 71) kind=fix-filed id={FIX_ID} dispatch=-")
    check(head in lines, f"inbox: a fix-filed head line names the filed issue and its source card (got {lines[1:6]})")
    at = lines.index(head)
    check(lines[at + 1] == f"  title: {TITLE}",
          f"inbox: the title is read from the excerpt when the event has no title field (got {lines[at + 1]!r})")
    check(lines[at + 2] == f"  url={FIX_URL}", f"inbox: the detail line carries the issue url (got {lines[at + 2]!r})")

    bare = f"- fix filed example-app#78 from -#- (PR -) kind=fix-filed id={BARE_ID} dispatch=-"
    check(bare in lines, "inbox: missing source fields read '-' and the event is still delivered")
    at = lines.index(bare)
    check(lines[at + 1] == "  title: -" and lines[at + 2] == "  url=-",
          f"inbox: a missing title and url read '-' (got {lines[at + 1:at + 3]})")

    titled = f"- fix filed example-app#79 from example-app#70 (PR 71) kind=fix-filed id={TITLED_ID} dispatch=-"
    check(titled in lines and lines[lines.index(titled) + 1] == "  title: Own title field",
          "inbox: a title field wins over the excerpt")

    check("- fleet-config#999: turn ended (claude) sid=a1b2c3d4 age=2m kind=? id=0a1b2c3d dispatch=-" in lines,
          "inbox: a v1 event line is unchanged beside the fix event")
    check("- fleet-config#1455: turn ended (claude) sid=c1b2c3d4 age=2m "
          f"kind=turn-end id={V2_ID} dispatch=d1" in lines,
          "inbox: a v2 turn-end line is unchanged")
    ack_line = next(line for line in lines if line.startswith("ACK="))
    check(all(event_id in ack_line for event_id in (FIX_ID, BARE_ID, TITLED_ID)),
          "inbox: every fix-filed event id is on the ACK line")

    ids = ack_line.split()[2:]
    code, out = run_cli(inbox, "ack", *ids)
    check(code == 0 and f"ACKED={len(ids)}" in out, f"ack: a fix-filed id retires like any other (exit {code}, {out.strip()!r})")
    check(co.count_pending(inbox) == 0, "count_pending: nothing pending once everything is acked")

finally:
    remove_dir(tmp)

_h.report_and_exit("test_chief_fix_filed")
