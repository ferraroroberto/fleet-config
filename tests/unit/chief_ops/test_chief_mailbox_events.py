"""The launcher's event kinds through the chief mailbox, one table row per kind.

Drives the real `chief_ops.py` reader (`inbox`, `ack`) against a temp inbox and pins
docs/chief-mailbox.md's "Part events", "Cap events", "Fix events", "CI events",
"Job events" and "Machine events" rules: the head line and the lines under it each
kind renders as, a missing field reading `-` rather than rejecting the event, the
event counted as pending by file name and claimed and acked like every kind, and
v1, v2, needs-input and job-failed lines rendering unchanged beside it. Nothing
touches the real `chief-inbox` or a live launcher, and no clock or port is
involved: the events are synthetic files.

A new kind is one `Row`. Cap limits and machine incidents folding have their own
steps below.

Run: this repo's `.venv` Python on `tests/unit/chief_ops/test_chief_mailbox_events.py` (also invoked by tests/run_acceptance.py)
"""
# test-value-exempt: merges six per-kind mailbox suites into one table; every case in it ran before

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from _mailbox_support import publish, run_cli, stamp  # noqa: E402
from _suite import _h, check, co  # noqa: E402,F401
from throwaway_dir import remove_dir  # noqa: E402

V2_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
NEEDS_INPUT_ID = "1a2b3c4d5e6f70819293a4b5c6d7e8f9"
NEIGHBOUR_JOB_ID = "a1a2a3a4a5a6a7a8b1b2b3b4b5b6b7b8"


def ident(n: int) -> str:
    """A made-up 32-hex event id."""
    return f"{n:02x}" * 16


def event(event_id: str, kind: str, name: str, ago: int = 30, **fields) -> dict:
    # The launcher's own events carry no worker and no excerpt unless the row adds them.
    return {"v": 2, "id": event_id, "kind": kind, "event": name, "launcher_sid": None, "repo": None,
            "number": None, "agent": None, "dispatch_id": None, "ts": stamp(ago), **fields}


def tail(kind: str, event_id: str) -> str:
    return f"kind={kind} id={event_id} dispatch=-"


def job_event(event_id: str, **fields) -> dict:
    return event(event_id, "job-failed", "JobFailed", 120, **{
        "job_id": "job-tracker", "job_name": "Job tracker snapshot", "run_id": "20261022-050000",
        "exit_code": 1, "outcome": "failed", "trigger": "schedule",
        "script_path": "E:/sample/app-one/run.bat", "repo": "app-one",
        "excerpt": "Traceback\nValueError: stale", "excerpt_source": "job-output", **fields})


def neighbours() -> tuple:
    """A v1, a v2 turn-end, a needs-input and a job-failed event, and the lines they must render as."""
    v1 = {"event": "Stop", "launcher_sid": "a1b2c3d4e5f60718", "repo": "fleet-config",
          "number": 999, "agent": "claude", "ts": stamp(150)}
    v2 = {**v1, "v": 2, "id": V2_ID, "kind": "turn-end", "launcher_sid": "c1b2c3d4e5f60718", "number": 1455,
          "dispatch_id": "d1", "excerpt": "Done: PR opened.", "excerpt_source": "payload"}
    needs = {**v1, "v": 2, "id": NEEDS_INPUT_ID, "kind": "needs-input", "event": "Notification",
             "launcher_sid": "d1b2c3d4e5f60718", "number": 1456, "dispatch_id": "d2",
             "excerpt": "permission: Bash git push (parent)", "excerpt_source": "prompt"}
    files = {"1700000000000-0a1b2c3d.json": v1, f"1700000000001-{V2_ID}.json": v2,
             f"1700000000002-{NEEDS_INPUT_ID}.json": needs,
             f"1700000000003-{NEIGHBOUR_JOB_ID}.json": job_event(NEIGHBOUR_JOB_ID, job_name="Neighbour job")}
    lines = [
        "- fleet-config#999: turn ended (claude) sid=a1b2c3d4 age=2m kind=? id=0a1b2c3d dispatch=-",
        f"- fleet-config#1455: turn ended (claude) sid=c1b2c3d4 age=2m kind=turn-end id={V2_ID} dispatch=d1",
        f"- fleet-config#1456: needs input (claude) sid=d1b2c3d4 age=2m kind=needs-input id={NEEDS_INPUT_ID} dispatch=d2",
        f"- job Neighbour job failed exit=1 run=20261022-050000 repo=app-one {tail('job-failed', NEIGHBOUR_JOB_ID)}",
    ]
    return files, lines


@dataclass
class Row:
    """One kind: the events to publish, and for each the head line, the lines right under it and
    whether no further indented line may follow."""

    name: str
    events: list
    blocks: list  # (head, [lines under it], closed)
    extra: Optional[Callable[[Path], None]] = None


def part_row() -> Row:
    host, plugin, bare = ident(1), ident(2), ident(3)
    recover = "example-restart --session-host"
    reason = "no heartbeat for 120s, automatic restart did not recover it"
    first = event(host, "part-down", "PartDown", part="session-host", label="Session host", reason=reason,
                  recover=recover, first_seen="2026-12-17T08:00:00Z")
    second = {**first, "id": plugin, "part": "channel-plugin:example-profile", "label": "Example plugin",
              "reason": "plugin server not listening", "recover": None, "first_seen": "2026-12-17T08:05:00Z"}
    third = {"v": 2, "id": bare, "kind": "part-down", "event": "PartDown", "ts": stamp(20)}
    return Row("part-down", [first, second, third], [
        (f"- part-down session-host since=2026-12-17T08:00:00Z {tail('part-down', host)}",
         [f"  reason: {reason}", f"  owner runs: {recover}"], True),
        # A null recover leaves the owner line out.
        (f"- part-down channel-plugin:example-profile since=2026-12-17T08:05:00Z {tail('part-down', plugin)}",
         ["  reason: plugin server not listening"], True),
        (f"- part-down - since=- {tail('part-down', bare)}", ["  reason: -"], True),
    ])


def cap_limits(inbox: Path) -> None:
    """A cap event that names its limit renders that limit's own words."""
    limits = [("admission_heavy_max", 4, 6, "heavy lanes max raised"),
              ("admission_cpu_max_pct", 75, 90, "CPU busy limit raised"),
              ("admission_free_mem_min_gb", 4, 2, "free memory minimum lowered"),
              ("admission_new_thing", 1, 2, "admission_new_thing changed")]
    for n, (limit, old, new, _) in enumerate(limits):
        publish(inbox, f"170000000001{n}-{ident(40 + n)}.json",
                event(ident(40 + n), "cap-raised", "CapRaised", limit=limit, old=old, new=new))
    code, out = run_cli(inbox, "inbox")
    for n, (limit, old, new, words) in enumerate(limits):
        want = f"- {words} old={old} new={new} {tail('cap-raised', ident(40 + n))}"
        check(code == 0 and want in out.splitlines(), f"inbox: a {limit} event names the limit (want {want!r})")


def cap_row() -> Row:
    cap, odd = ident(4), ident(5)
    return Row("cap-raised", [event(cap, "cap-raised", "CapRaised", old=2, new=3),
                              event(odd, "cap-raised", "CapRaised", old="two", new=None)], [
        (f"- worker cap raised old=2 new=3 {tail('cap-raised', cap)}", [], True),
        (f"- worker cap raised old=- new=- {tail('cap-raised', odd)}", [], True),  # a non-integer bound
    ], cap_limits)


def fix_row() -> Row:
    filed, bare, titled = ident(6), ident(7), ident(8)
    title = "Proof doubt: the restart step is not shown"
    url = "https://github.com/example-owner/example-app/issues/77"
    # The new issue's repo/number, the Done card in `source_*`, and the title only inside the excerpt line.
    first = event(filed, "fix-filed", "FixFiled", repo="example-app", number=77, url=url,
                  source_repo="example-app", source_issue=70, source_pr=71, excerpt_source="board",
                  excerpt=f"Filed from the proof judge's doubt on example-app#70 (PR #71): {title}")
    second = {"v": 2, "id": bare, "kind": "fix-filed", "event": "FixFiled", "repo": "example-app",
              "number": 78, "ts": stamp(20)}
    third = {**first, "id": titled, "number": 79, "title": "Own title field"}
    source = "from example-app#70 (PR 71)"
    return Row("fix-filed", [first, second, third], [
        (f"- fix filed example-app#77 {source} {tail('fix-filed', filed)}", [f"  title: {title}", f"  url={url}"], False),
        (f"- fix filed example-app#78 from -#- (PR -) {tail('fix-filed', bare)}", ["  title: -", "  url=-"], True),
        # A title field wins over the excerpt.
        (f"- fix filed example-app#79 {source} {tail('fix-filed', titled)}", ["  title: Own title field"], False),
    ])


def ci_row() -> Row:
    full, bare = ident(9), ident(10)
    url = "https://github.com/example-owner/example-app/actions/runs/7001234567"
    first = event(full, "ci-failed", "push", 120, repo="example-app", workflow="CI", run_id=7001234567, run_url=url,
                  head_sha="9f8e7d6c5b4a39281706f5e4d3c2b1a099887766", conclusion="failure",
                  created_at="2026-11-09T14:03:21Z", failed_jobs=["unit-tests", "lint"],
                  excerpt="FAILED tests/test_x.py::test_y\nAssertionError: 1 != 2", excerpt_source="ci-log")
    second = {**first, "id": bare, "workflow": "Nightly", "run_id": 7001234999, "head_sha": None,
              "conclusion": "startup_failure", "event": "schedule", "failed_jobs": [], "run_url": None,
              "created_at": None, "excerpt": None, "excerpt_source": None,
              "excerpt_unavailable": "the run has no failed step log"}
    return Row("ci-failed", [first, second], [
        (f"- ci CI failed repo=example-app sha=9f8e7d6 run=7001234567 {tail('ci-failed', full)}",
         [f"  conclusion=failure event=push at=2026-11-09T14:03:21Z jobs=unit-tests, lint url={url}",
          "  excerpt (ci-log, 53 chars):", "  | FAILED tests/test_x.py::test_y", "  | AssertionError: 1 != 2"], False),
        (f"- ci Nightly failed repo=example-app sha=- run=7001234999 {tail('ci-failed', bare)}",
         ["  conclusion=startup_failure event=schedule at=- jobs=- url=-",
          "  excerpt: unavailable (the run has no failed step log)"], False),
    ])


def job_row() -> Row:
    plain, unsure, reaped, silent, odd = (ident(n) for n in range(11, 16))
    # The shape the launcher writes for a run still going: no exit code, no outcome, no excerpt.
    quiet = event(silent, "job-silent", "JobSilent", job_id="nightly-sync", job_name="Nightly sync",
                  run_id="20261218-050000", quiet_seconds=1800, bound_seconds=3600, trigger="schedule",
                  script_path="jobs/nightly_sync.bat", repo="example-repo")
    events = [
        job_event(plain),
        job_event(unsure, outcome="not-confirmed", trigger="webhook", job_name="Nightly sync"),
        job_event(reaped, exit_code=None, repo=None, trigger="some-future-trigger", job_name="Reaped job",
                  excerpt=None, excerpt_source=None, excerpt_unavailable="output.log is missing or empty"),
        quiet,
        {**quiet, "id": odd, "job_name": None, "job_id": None, "run_id": None, "repo": None, "trigger": "",
         "script_path": None, "quiet_seconds": "half an hour", "bound_seconds": None},
    ]
    script = "script=E:/sample/app-one/run.bat"
    return Row("job-failed and job-silent", events, [
        (f"- job Job tracker snapshot failed exit=1 run=20261022-050000 repo=app-one {tail('job-failed', plain)}",
         [f"  job_id=job-tracker trigger=schedule {script}", "  excerpt (job-output, 27 chars):",
          "  | Traceback", "  | ValueError: stale"], False),
        # `not-confirmed` never reads as a plain failure; any trigger renders as-is.
        (f"- job Nightly sync failed exit=1 run=20261022-050000 repo=app-one outcome=not-confirmed "
         f"{tail('job-failed', unsure)}", [f"  job_id=job-tracker trigger=webhook {script}"], False),
        (f"- job Reaped job failed exit=- run=20261022-050000 repo=- {tail('job-failed', reaped)}",
         [f"  job_id=job-tracker trigger=some-future-trigger {script}",
          "  excerpt: unavailable (output.log is missing or empty)"], False),
        (f"- job Nightly sync silent quiet=1800s bound=3600s run=20261218-050000 repo=example-repo "
         f"{tail('job-silent', silent)}", ["  job_id=nightly-sync trigger=schedule script=jobs/nightly_sync.bat"], True),
        (f"- job - silent quiet=- bound=- run=- repo=- {tail('job-silent', odd)}",
         ["  job_id=- trigger=- script=-"], True),
    ])


INCIDENT = "2026-11-15T16:20:05Z"
VERDICT = "http://127.0.0.1:8000/admin/api/machines/health"


def machine_event(event_id: str, **fields) -> dict:
    return event(event_id, "machine-critical", "MachineCritical", **{
        "host": "example-host", "metric": "tcp_ephemeral_ports", "value": 61200, "threshold": 60000,
        "offenders": [
            {"name": "example-app-webapp", "pid": 4242, "owner": "fleet", "repo": "example-app", "value": 18400},
            {"name": "other.exe", "pid": 977, "owner": "non-fleet", "repo": None, "value": 9100}],
        "verdict_url": VERDICT, "first_seen": INCIDENT, **fields})


def machine_head(event_id: str, metric: str = "tcp_ephemeral_ports", value: str = "61200", extra: str = "") -> str:
    return (f"- machine example-host critical metric={metric} value={value} threshold=60000{extra} "
            f"{tail('machine-critical', event_id)}")


def machine_incidents(inbox: Path) -> None:
    """The offender cap, and two events of one incident (host + metric + first_seen) folding to one."""
    first, repeat, later, other, no_key_a, no_key_b = (ident(n) for n in range(20, 26))
    many = [{"name": f"proc{n}", "pid": n, "owner": "unknown", "repo": None, "value": 100 - n} for n in range(8)]
    publish(inbox, f"1700000000010-{first}.json", machine_event(first, offenders=many))
    code, out = run_cli(inbox, "inbox")
    lines = out.rstrip("\n").splitlines()
    shown = [line for line in lines if line.startswith("  offender ")]
    check(len(shown) == 5 and "  offenders: 3 more at the verdict" in lines,
          f"inbox: only the top five offenders render, the rest are counted (got {len(shown)} rows)")
    run_cli(inbox, "ack", first)

    for n, body in enumerate((
            machine_event(first), machine_event(repeat, value=61900),
            machine_event(later, first_seen="2026-11-15T19:00:00Z"),
            machine_event(other, metric="udp_ports", value=900),
            machine_event(no_key_a, first_seen=None), machine_event(no_key_b, first_seen=None))):
        publish(inbox, f"170000000002{n}-{body['id']}.json", body)
    check(co.count_pending(inbox) == 6, "count_pending: the file-name count does not fold events (6 of 6)")

    code, out = run_cli(inbox, "inbox")
    lines = out.rstrip("\n").splitlines()
    check(lines[0] == "INBOX=events n=5 reoffered=0 dropped=0",
          f"inbox: two events of one incident collapse to one (header got {lines[0]!r})")
    check(machine_head(first, extra=" repeats=1") in lines,
          "inbox: the oldest event of the incident is kept and shows repeats=1")
    check(not any(f"id={repeat}" in line for line in lines), "inbox: the folded event renders no line of its own")
    check(any(f"id={later}" in line for line in lines), "inbox: a later first_seen is a new incident and stays separate")
    check(machine_head(other, metric="udp_ports", value="900") in lines, "inbox: another metric on the same host stays separate")
    check(any(f"id={no_key_a}" in line for line in lines) and any(f"id={no_key_b}" in line for line in lines),
          "inbox: events without a first_seen are never folded")
    ids = next(line for line in lines if line.startswith("ACK=")).split()[2:]
    check(repeat in ids and len(ids) == 6, f"inbox: the one ACK line names the folded id too (got {len(ids)} ids)")
    check(len(list((inbox / ".claimed").glob("*.json"))) == 6,
          "inbox: all six files are claimed and none is deleted at fold time")
    code, out = run_cli(inbox, "ack", *ids)
    check(code == 0 and f"ACKED={len(ids)}" in out,
          f"ack: one ack retires the kept and the folded event (exit {code}, {out.strip()!r})")
    check(co.count_pending(inbox) == 0 and not list((inbox / ".claimed").glob("*.json")),
          "ack: nothing is left pending or claimed")


def machine_row() -> Row:
    full, bare = ident(16), ident(17)
    second = {"v": 2, "id": bare, "kind": "machine-critical", "event": "MachineCritical", "ts": stamp(20),
              "offenders": "not a list"}
    return Row("machine-critical", [machine_event(full), second], [
        (machine_head(full), [f"  first_seen={INCIDENT} verdict={VERDICT}",
                              "  offender example-app-webapp pid=4242 owner=fleet repo=example-app value=18400",
                              "  offender other.exe pid=977 owner=non-fleet repo=- value=9100"], True),
        (f"- machine - critical metric=- value=- threshold=- {tail('machine-critical', bare)}",
         ["  first_seen=- verdict=-", "  offenders: none listed"], True),
    ], machine_incidents)


def run_row(row: Row, tmp: Path) -> None:
    inbox = tmp / row.name.split()[0]
    files, unchanged = neighbours()
    for n, body in enumerate(row.events):
        files[f"170000000000{n + 4}-{body['id']}.json"] = body
    for file_name, body in files.items():
        publish(inbox, file_name, body)
    total = len(files)
    check(co.count_pending(inbox) == total, f"{row.name}: every event counts as pending like every kind ({total})")

    code, out = run_cli(inbox, "inbox")
    lines = out.rstrip("\n").splitlines()
    check(code == 0 and lines[0] == f"INBOX=events n={total} reoffered=0 dropped=0",
          f"{row.name}: the header counts all {total} events (exit {code}, got {lines[:1]})")
    for head, under, closed in row.blocks:
        check(head in lines, f"{row.name}: head line {head!r} (got {lines})")
        at = lines.index(head) + 1 if head in lines else len(lines)
        got = lines[at:at + len(under)]
        after = lines[at + len(under):at + len(under) + 1]
        check(got == under and not (closed and after and after[0].startswith("  ")),
              f"{row.name}: the lines under {head!r} are {under} (got {got}, then {after})")
    for line in unchanged:
        check(line in lines, f"{row.name}: a neighbouring line is unchanged beside it (want {line!r})")

    ack = next((line for line in lines if line.startswith("ACK=")), "")
    ids = ack.split()[2:]
    check(all(body["id"] in ids for body in row.events), f"{row.name}: every event id is on the ACK line (got {ids})")
    code, out = run_cli(inbox, "ack", *ids)
    check(code == 0 and f"ACKED={len(ids)}" in out, f"{row.name}: its ids retire like any other (exit {code}, {out.strip()!r})")
    check(co.count_pending(inbox) == 0, f"{row.name}: nothing pending once everything is acked")
    if row.extra is not None:
        row.extra(inbox)


tmp = Path(tempfile.mkdtemp(prefix="chief_mailbox_events_"))
try:
    for row in (part_row(), cap_row(), fix_row(), ci_row(), job_row(), machine_row()):
        run_row(row, tmp)
finally:
    remove_dir(tmp)

_h.report_and_exit("test_chief_mailbox_events")
