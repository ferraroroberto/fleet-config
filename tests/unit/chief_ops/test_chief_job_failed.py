"""A failed or silent app-launcher Job goes through the chief mailbox as `kind=job-failed` or `kind=job-silent`.

Drives the real `chief_ops.py` reader (`inbox`) against a temp
inbox and pins docs/chief-mailbox.md's "Job events" rules: the head line and
detail line a Job event renders as, a null `exit_code`/`repo` reading `-`,
`not-confirmed` never reading as a plain failure, any trigger rendered as-is,
a `job-silent` warning beside them (quiet time against the bound, a missing
field or non-numeric duration reading `-`, no excerpt lines), the event
counted as pending by file name like every kind, and v1, v2 and needs-input
events rendering unchanged beside it. Nothing touches the real
`chief-inbox` or a live launcher.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/unit/chief_ops/test_chief_job_failed.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from _mailbox_support import publish, run_cli, stamp  # noqa: E402
from _suite import _h, check, co  # noqa: E402,F401
from throwaway_dir import remove_dir  # noqa: E402

JOB_ID = "6b1f0c2e9d3a4f58a7c4e1d2b3a49586"
NOT_CONFIRMED_ID = "7c2a1d3f0e4b5a69b8d5f2e3c4b5a697"
REAPED_ID = "8d3b2e4a1f5c6b7ac9e6a3f4d5c6b7a8"
V2_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
NEEDS_INPUT_ID = "1a2b3c4d5e6f70819293a4b5c6d7e8f9"
SILENT_ID = "2b3c4d5e6f708192a3b4c5d6e7f80921"
SILENT_ODD_ID = "3c4d5e6f708192a3b4c5d6e7f8091032"


def job_event(event_id: str, **fields) -> dict:
    return {"v": 2, "id": event_id, "kind": "job-failed", "event": "JobFailed",
            "job_id": "job-tracker", "job_name": "Job tracker snapshot", "run_id": "20261022-050000",
            "exit_code": 1, "outcome": "failed", "trigger": "schedule",
            "script_path": "E:/automation/life-os/run.bat", "repo": "life-os",
            "launcher_sid": None, "number": None, "agent": None, "dispatch_id": None,
            "ts": stamp(120), "excerpt": "Traceback\nValueError: stale", "excerpt_source": "job-output",
            **fields}


def silent_event(event_id: str, **fields) -> dict:
    # The shape the launcher writes for a run still going: no exit code, no outcome, no excerpt.
    return {"v": 2, "id": event_id, "kind": "job-silent", "event": "JobSilent",
            "job_id": "nightly-sync", "job_name": "Nightly sync", "run_id": "20261218-050000",
            "quiet_seconds": 1800, "bound_seconds": 3600, "trigger": "schedule",
            "script_path": "jobs/nightly_sync.bat", "repo": "example-repo",
            "launcher_sid": None, "number": None, "agent": None, "dispatch_id": None,
            "ts": stamp(30), **fields}


HEAD = "- job Job tracker snapshot failed exit=1 run=20261022-050000 repo=life-os"
DETAIL = "  job_id=job-tracker trigger=schedule script=E:/automation/life-os/run.bat"

tmp = Path(tempfile.mkdtemp(prefix="chief_job_failed_"))
try:
    # ---- inbox: a job event beside v1, v2 and needs-input events ----
    inbox = tmp / "inbox"
    v1 = {"event": "Stop", "launcher_sid": "a1b2c3d4e5f60718", "repo": "fleet-config",
          "number": 999, "agent": "claude", "ts": stamp(150)}
    publish(inbox, "1700000000000-0a1b2c3d.json", v1)
    publish(inbox, f"1700000000001-{V2_ID}.json", {
        **v1, "launcher_sid": "c1b2c3d4e5f60718", "number": 1455, "v": 2, "id": V2_ID,
        "kind": "turn-end", "dispatch_id": "d1", "excerpt": "Done: PR opened.", "excerpt_source": "payload"})
    publish(inbox, f"1700000000002-{NEEDS_INPUT_ID}.json", {
        **v1, "launcher_sid": "d1b2c3d4e5f60718", "number": 1456, "v": 2, "id": NEEDS_INPUT_ID,
        "kind": "needs-input", "event": "Notification", "dispatch_id": "d2",
        "excerpt": "permission: Bash git push (parent)", "excerpt_source": "prompt"})
    publish(inbox, f"1700000000003-{JOB_ID}.json", job_event(JOB_ID))
    publish(inbox, f"1700000000004-{NOT_CONFIRMED_ID}.json", job_event(
        NOT_CONFIRMED_ID, outcome="not-confirmed", trigger="webhook", job_name="Nightly sync"))
    publish(inbox, f"1700000000005-{REAPED_ID}.json", job_event(
        REAPED_ID, exit_code=None, repo=None, trigger="some-future-trigger", job_name="Reaped job",
        excerpt=None, excerpt_source=None, excerpt_unavailable="output.log is missing or empty"))
    publish(inbox, f"1700000000006-{SILENT_ID}.json", silent_event(SILENT_ID))
    publish(inbox, f"1700000000007-{SILENT_ODD_ID}.json", silent_event(
        SILENT_ODD_ID, job_name=None, job_id=None, run_id=None, repo=None, trigger="", script_path=None,
        quiet_seconds="half an hour", bound_seconds=None))

    check(co.count_pending(inbox) == 8, "count_pending: job events count like every kind (8 of 8 pending)")

    code, out = run_cli(inbox, "inbox")
    lines = out.rstrip("\n").splitlines()
    check(code == 0 and lines[0] == "INBOX=events n=8 reoffered=0 dropped=0",
          f"inbox: header counts all eight events (exit {code}, got {lines[:1]})")
    check(f"{HEAD} kind=job-failed id={JOB_ID} dispatch=-" in lines,
          "inbox: a job-failed event renders 'job <name> failed exit=<n> run=<id> repo=<repo>' plus kind/id/dispatch")
    at = lines.index(f"{HEAD} kind=job-failed id={JOB_ID} dispatch=-")
    check(lines[at + 1:at + 5] == [DETAIL, "  excerpt (job-output, 27 chars):", "  | Traceback", "  | ValueError: stale"],
          f"inbox: the detail line and the excerpt lines follow the head line (got {lines[at + 1:at + 5]})")
    check("- job Nightly sync failed exit=1 run=20261022-050000 repo=life-os outcome=not-confirmed "
          f"kind=job-failed id={NOT_CONFIRMED_ID} dispatch=-" in lines,
          "inbox: a not-confirmed run is marked outcome=not-confirmed, never a bare failure")
    check("  job_id=job-tracker trigger=webhook script=E:/automation/life-os/run.bat" in lines,
          "inbox: the webhook trigger renders as-is")
    reaped = f"- job Reaped job failed exit=- run=20261022-050000 repo=- kind=job-failed id={REAPED_ID} dispatch=-"
    check(reaped in lines, "inbox: a null exit_code and repo read '-'")
    at = lines.index(reaped)
    check(lines[at + 1:at + 3] == ["  job_id=job-tracker trigger=some-future-trigger script=E:/automation/life-os/run.bat",
                                   "  excerpt: unavailable (output.log is missing or empty)"],
          f"inbox: an unknown trigger renders as-is and an absent excerpt says why (got {lines[at + 1:at + 3]})")
    check("- fleet-config#999: turn ended (claude) sid=a1b2c3d4 age=2m kind=? id=0a1b2c3d dispatch=-" in lines,
          "inbox: a v1 event line is unchanged beside the job events")
    check("- fleet-config#1455: turn ended (claude) sid=c1b2c3d4 age=2m "
          f"kind=turn-end id={V2_ID} dispatch=d1" in lines,
          "inbox: a v2 turn-end line is unchanged")
    check("- fleet-config#1456: needs input (claude) sid=d1b2c3d4 age=2m "
          f"kind=needs-input id={NEEDS_INPUT_ID} dispatch=d2" in lines,
          "inbox: a needs-input line is unchanged")
    silent = ("- job Nightly sync silent quiet=1800s bound=3600s run=20261218-050000 repo=example-repo "
              f"kind=job-silent id={SILENT_ID} dispatch=-")
    check(silent in lines, "inbox: a job-silent event renders the quiet time against the bound, run and repo")
    at = lines.index(silent)
    check(lines[at + 1] == "  job_id=nightly-sync trigger=schedule script=jobs/nightly_sync.bat"
          and not lines[at + 2].startswith("  "),
          f"inbox: a job-silent event has a detail line and no excerpt lines (got {lines[at + 1:at + 3]})")
    odd = f"- job - silent quiet=- bound=- run=- repo=- kind=job-silent id={SILENT_ODD_ID} dispatch=-"
    check(odd in lines and lines[lines.index(odd) + 1] == "  job_id=- trigger=- script=-",
          "inbox: missing fields and a non-numeric duration read '-' and the event is still delivered")
    ack_line = next(line for line in lines if line.startswith("ACK="))
    check(all(i in ack_line for i in (JOB_ID, NOT_CONFIRMED_ID, REAPED_ID, SILENT_ID, SILENT_ODD_ID)),
          "inbox: every job event id is on the ACK line")

    ids = ack_line.split()[2:]
    code, out = run_cli(inbox, "ack", *ids)
    check(code == 0 and f"ACKED={len(ids)}" in out, f"ack: a job-failed id retires like any other (exit {code}, {out.strip()!r})")
    check(co.count_pending(inbox) == 0, "count_pending: nothing pending once everything is acked")

finally:
    remove_dir(tmp)

_h.report_and_exit("test_chief_job_failed")
