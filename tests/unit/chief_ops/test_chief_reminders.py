"""The chief's follow-up reminders: the plan field, `plan remind`, and the `kind=reminder` mailbox event.

Drives the real `chief_ops.py` CLI (`plan remind`, `plan fire-reminders`, `inbox`,
`ack`) in process against a temp plan and the temp inbox beside it, and pins
docs/chief-plan.md's reminder rules and docs/chief-mailbox.md's "Reminder events":
malformed input writing nothing, one event per due reminder however often it is
evaluated, an unreadable fact reported as unknown, and other kinds rendering
unchanged beside it. Nothing touches the real plan, `chief-inbox` or a launcher.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/unit/chief_ops/test_chief_reminders.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _mailbox_support import publish, run_cli, stamp  # noqa: E402
from _suite import _h, check, co  # noqa: E402,F401
from chief import reminders  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

cp = reminders.chief_plan  # `_suite` puts skills/_lib on sys.path, so it is not importable above it
NOW = datetime(2026, 12, 3, 4, 0, 0, tzinfo=timezone.utc)
SET_AT = NOW - timedelta(hours=6)
AT_NOW = ["--now", "2026-12-03T04:00:00Z"]
V2_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
ODD_ID = "5e6f708192a3b4c5d6e7f80910213244"
JOB = "fleet-private-backup"


def plan_cli(path: Path, *argv: str) -> "tuple[int, str, str]":
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code, out = run_cli(path.parent / "chief-inbox", "plan", "--plan-file", str(path), *argv)
    return code, out, err.getvalue()


def event_files(path: Path) -> list:
    return sorted((path.parent / "chief-inbox").glob("*.json"))


def seed(path: Path, when: str, ref: str = "fleet-config#9") -> str:
    ids: list = []
    cp.update(path, lambda d: ids.append(cp.add_reminder(d, ref, when, "check the smoke result", now=SET_AT)))
    return ids[0]


def run_at(minutes: int, run_id: str, outcome: str = "success") -> dict:
    """A finished Job run, `minutes` after the reminders were set."""
    return {"run_id": run_id, "finished_at": (SET_AT + timedelta(minutes=minutes)).isoformat(), "outcome": outcome}


def fresh(root: Path, name: str) -> Path:
    folder = root / name
    folder.mkdir()
    return folder / "chief-plan.json"


def check_add(root: Path) -> None:
    path = fresh(root, "add")
    code, out, _ = plan_cli(path, "remind", "fleet-config#9", "--when", "2026-12-03T03:00:00Z", "--note", "check it")
    check(code == 0 and out.startswith("PLAN=written ") and " id=" in out and len(out.splitlines()) == 1,
          f"remind: one PLAN=written line with the id ({code}, {out!r})")
    code, _, _ = plan_cli(path, "remind", "fleet-config#10", "--when", f"after-job:{JOB}", "--note", "read the run")
    check(code == 0, "remind: --when after-job:<id> is accepted")
    plan_cli(path, "remind", "fleet-config#11", "--when", "2026-12-03T05:00:00+02:00", "--note", "offset")
    rows = cp.load(path)["reminders"]
    check([r["when"] for r in rows] == ["2026-12-03T03:00:00Z", f"after-job:{JOB}", "2026-12-03T03:00:00Z"],
          f"remind: an offset is stored as UTC ({[r['when'] for r in rows]})")
    check(set(rows[0]) == {"id", "ref", "when", "note", "set_at"}, f"remind: the stored row's fields ({sorted(rows[0])})")

    before = path.read_bytes()
    good = ["--when", "2026-12-03T03:00:00Z"]
    for label, argv in {
        "a time with no offset": ["fleet-config#9", "--when", "2026-12-03T03:00:00", "--note", "n"],
        "a date alone": ["fleet-config#9", "--when", "2026-12-03", "--note", "n"],
        "a month 13": ["fleet-config#9", "--when", "2026-13-03T03:00:00Z", "--note", "n"],
        "an unknown trigger": ["fleet-config#9", "--when", "after-run:x", "--note", "n"],
        "an empty job id": ["fleet-config#9", "--when", "after-job:", "--note", "n"],
        "a malformed job id": ["fleet-config#9", "--when", "after-job:Bad Job", "--note", "n"],
        "an over-long job id": ["fleet-config#9", "--when", "after-job:" + "a" * 65, "--note", "n"],
        "an unqualified ref": ["#9", *good, "--note", "n"],
        "an empty note": ["fleet-config#9", *good, "--note", "  "],
        "an over-long note": ["fleet-config#9", *good, "--note", "x" * (cp.MAX_TEXT + 1)],
        "a two-line note": ["fleet-config#9", *good, "--note", "a\nb"],
        "no note": ["fleet-config#9", *good],
        "no arguments": [],
        "two modes at once": ["--list", "--drop", "ab"],
        "an unknown id to drop": ["--drop", "zz"],
        "an empty id to drop": ["--drop", ""],
    }.items():
        code, out, err = plan_cli(path, "remind", *argv)
        check(code == 2 and not out and "ERROR" in err and path.read_bytes() == before,
              f"remind: {label} exits 2 with nothing written ({code}, {out!r}, {err[:80]!r})")

    code, out, _ = plan_cli(path, "remind", "--list")
    check(code == 0 and out.splitlines()[-1] == "REMINDERS=3 pending=3" and path.read_bytes() == before,
          f"remind --list: every row and the counts, writing nothing ({out.splitlines()[-1:]})")
    for row in rows:
        code, out, _ = plan_cli(path, "remind", "--drop", row["id"][:12])
        check(code == 0 and out.rstrip().endswith(f"id={row['id']}"), "remind --drop: a unique prefix drops that row")
    check("reminders" not in cp.load(path), "remind --drop: the last drop leaves the plan shape without reminders")


def check_plan_file(root: Path) -> None:
    path = fresh(root, "file")

    def fill(doc: dict) -> None:
        cp.add_item(doc, "app-launcher#2", "in flight", status="building")
        cp.set_lane(doc, "app-launcher", "building", item="#2")
        cp.add_waiting(doc, "Remember the last tab?", ref="app-launcher#2")

    cp.update(path, fill, now=NOW)
    plain = cp.load(path)
    seed(path, "2026-12-03T03:00:00Z")
    doc = cp.load(path)
    check(cp.validate(doc) == [], "a plan with reminders validates")
    known = cp.TOP_FIELDS - {"updated_at"}
    check({k: v for k, v in doc.items() if k in known} == {k: v for k, v in plain.items() if k in known},
          "every field a reminder-blind reader knows is unchanged")
    check("reminders" not in plain and cp.validate(plain) == [], "a plan written without reminders still validates")
    row = doc["reminders"][0]
    for label, value in {
        "a list that is not one": {},
        "an unknown field": [{**row, "extra": 1}],
        "a repeated id": [row, row],
        "a when that is not canonical": [{**row, "when": "2026-12-03T03:00:00+00:00"}],
        "a fired_at that is not a stamp": [{**row, "fired_at": "soon"}],
    }.items():
        check(cp.validate({**doc, "reminders": value}) != [], f"validate refuses {label}")

    old = fresh(root, "prune")
    seed(old, "2026-12-03T03:00:00Z")
    check(len(reminders.fire(old, NOW, None, published_at=NOW).fired) == 1, "a due row fires")
    cp.update(old, lambda d: cp.add_reminder(d, "a#1", "after-job:x", "n", now=NOW + timedelta(days=14)))
    check(len(cp.load(old)["reminders"]) == 2, "a fired row is kept for 14 days")
    cp.update(old, lambda d: cp.add_reminder(d, "a#1", "after-job:x", "n", now=NOW + timedelta(days=15)))
    check(all("fired_at" not in r for r in cp.load(old)["reminders"]), "a fired row older than that goes on the next add")


def check_time(root: Path) -> None:
    path = fresh(root, "time")
    due = seed(path, "2026-12-03T04:00:00Z")
    seed(path, "2026-12-03T04:00:01Z")
    before = path.read_bytes()
    code, out, _ = plan_cli(path, "fire-reminders", "--now", "2026-12-03T03:59:59Z")
    check(code == 0 and out.strip() == "REMINDERS=evaluated fired=0 pending=2 unknown=0"
          and path.read_bytes() == before and not event_files(path),
          f"fire: nothing due publishes nothing and leaves the plan byte-identical ({out!r})")
    code, out, _ = plan_cli(path, "fire-reminders", *AT_NOW)
    check(code == 0 and out.splitlines() == [
        f"REMINDER_FIRED={due} fleet-config#9 when=2026-12-03T04:00:00Z",
        "REMINDERS=evaluated fired=1 pending=1 unknown=0"], f"fire: a reminder is due at its own second ({out!r})")
    files = event_files(path)
    check(len(files) == 1 and files[0].name.endswith(f"-{due}.json"), "fire: exactly one event, its id the reminder's")
    event = json.loads(files[0].read_text(encoding="utf-8"))
    check((event["kind"], event["id"], event["reminder_id"], event["ref"], event["note"], event["when"])
          == ("reminder", due, due, "fleet-config#9", "check the smoke result", "2026-12-03T04:00:00Z"),
          "fire: the event carries the ref, note, when and reminder id")
    code, out, _ = plan_cli(path, "fire-reminders", *AT_NOW)
    check("fired=0" in out and len(event_files(path)) == 1, "fire: a second evaluation of a fired reminder yields none")
    run_cli(path.parent / "chief-inbox", "inbox")
    run_cli(path.parent / "chief-inbox", "ack", due)
    plan_cli(path, "fire-reminders", *AT_NOW)
    check(not event_files(path), "fire: nor after the event was acked")

    code, _, err = plan_cli(path, "fire-reminders", "--now", "tomorrow")
    check(code == 2 and "ERROR" in err, "fire: a malformed --now exits 2")


def check_after_job(root: Path) -> None:
    cases = {
        "no facts": (None, "unknown"),
        "a job the facts do not name": ({"other": [run_at(5, "r1")]}, "unknown"),
        "a null record list": ({JOB: None}, "unknown"),
        "an unreadable record alone": ({JOB: [{"run_id": "r1"}]}, "unknown"),
        "a finish time with no offset": ({JOB: [{**run_at(5, "r1"), "finished_at": "2026-12-03T03:00:00"}]}, "unknown"),
        "a record that is not an object": ({JOB: ["r1"]}, "unknown"),
        "a null outcome": ({JOB: [{**run_at(5, "r1"), "outcome": None}]}, "unknown"),
        "no finished run": ({JOB: []}, "pending"),
        "a run finished before it was set": ({JOB: [run_at(-5, "r0")]}, "pending"),
        "a run finished as it was set": ({JOB: [run_at(0, "r0")]}, "pending"),
        "a failed run": ({JOB: [run_at(-5, "r0"), run_at(9, "r2"), run_at(5, "r1", "failed")]}, "fired"),
        "a finished run beside an unreadable one": ({JOB: [{}, run_at(5, "r1", "failed")]}, "fired"),
    }
    for i, (label, (runs, want)) in enumerate(cases.items()):
        path = fresh(root, f"job{i}")
        rid = seed(path, f"after-job:{JOB}")
        before = path.read_bytes()
        argv = []
        if runs is not None:
            facts = path.parent / "runs.json"
            facts.write_text(json.dumps(runs), encoding="utf-8")
            argv = ["--runs", str(facts)]
        code, out, _ = plan_cli(path, "fire-reminders", *AT_NOW, *argv)
        counts = {"fired": 0, "pending": 0, "unknown": 0, want: 1}
        summary = "REMINDERS=evaluated " + " ".join(f"{k}={v}" for k, v in counts.items())
        check(code == (1 if want == "unknown" else 0) and out.splitlines()[-1] == summary,
              f"after-job: {label} is {want} ({code}, {out!r})")
        if want == "fired":
            event = json.loads(event_files(path)[0].read_text(encoding="utf-8"))
            check((event["job_id"], event["run_id"], event["outcome"]) == (JOB, "r1", "failed"),
                  f"after-job: {label}: the event names the first run to finish after it was set")
        else:
            check(path.read_bytes() == before and not event_files(path),
                  f"after-job: {label} publishes and marks nothing")
        if want == "unknown":
            check(f"REMINDER_UNKNOWN={rid} " in out, f"after-job: {label} names the reminder it could not evaluate")

    path = fresh(root, "badfacts")
    seed(path, f"after-job:{JOB}")
    due = seed(path, "2026-12-03T03:00:00Z")
    facts = path.parent / "runs.json"
    facts.write_text("{not json", encoding="utf-8")
    code, out, _ = plan_cli(path, "fire-reminders", *AT_NOW, "--runs", str(facts))
    check(code == 1 and f"REMINDER_FIRED={due} " in out and "fired=1 pending=0 unknown=1" in out,
          f"fire: unreadable facts leave the after-job row unknown and the time row still fires ({out!r})")


def check_failures(root: Path) -> None:
    path = fresh(root, "corrupt")
    path.write_text("{not json", encoding="utf-8")
    code, out, _ = plan_cli(path, "fire-reminders", *AT_NOW)
    check(code == 1 and out.startswith("REMINDERS=unknown reason=") and path.read_text(encoding="utf-8") == "{not json"
          and not event_files(path), f"fire: an unreadable plan is unknown and left alone ({code}, {out!r})")

    def refuse(*_args: object) -> None:
        raise PermissionError("denied")

    path = fresh(root, "denied")
    rid = seed(path, "2026-12-03T03:00:00Z")
    real = co.mailbox.write_event
    co.mailbox.write_event = refuse
    try:
        code, out, _ = plan_cli(path, "fire-reminders", *AT_NOW)
    finally:
        co.mailbox.write_event = real
    check(code == 1 and f"REMINDER_UNKNOWN={rid} " in out and "fired_at" not in cp.load(path)["reminders"][0],
          f"fire: an event that could not be written leaves the reminder unfired and unknown ({out!r})")

    # A crash between the publish and the mark: the event is out, the row is not marked.
    def fire_without_mark(target: Path) -> "tuple[int, str, str]":
        real_write = cp.write_rows
        cp.write_rows = refuse
        try:
            return plan_cli(target, "fire-reminders", *AT_NOW)
        finally:
            cp.write_rows = real_write

    code, out, _ = fire_without_mark(path)
    check(code == 1 and out.startswith("REMINDERS=unknown") and len(event_files(path)) == 1,
          f"fire: a mark that could not be written is unknown, never fired ({out!r})")
    plan_cli(path, "fire-reminders", *AT_NOW)
    check(len(event_files(path)) == 1 and "fired_at" in cp.load(path)["reminders"][0],
          "fire: the next evaluation finds that event and only marks the row")

    path = fresh(root, "claimed")
    seed(path, "2026-12-03T03:00:00Z")
    fire_without_mark(path)
    run_cli(path.parent / "chief-inbox", "inbox")
    plan_cli(path, "fire-reminders", *AT_NOW)
    check(not event_files(path) and "fired_at" in cp.load(path)["reminders"][0],
          "fire: an event the chief already claimed counts as published")


def check_race(root: Path) -> None:
    """Two evaluations both see the reminder due before either takes the lock; one event comes out."""
    path = fresh(root, "race")
    seed(path, "2026-12-03T03:00:00Z")
    barrier, local, real = threading.Barrier(2, timeout=60), threading.local(), cp.load
    results: list = []

    def load_together(target: Path) -> dict:
        doc = real(target)
        if not getattr(local, "met", False):
            local.met = True
            barrier.wait()
        return doc

    cp.load = load_together
    try:
        threads = [threading.Thread(target=lambda: results.append(reminders.fire(path, NOW, None))) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
    finally:
        cp.load = real
    check(sorted(len(r.fired) for r in results) == [0, 1] and len(event_files(path)) == 1,
          f"fire: two racing evaluations publish one event ({[len(r.fired) for r in results]})")


def check_inbox(root: Path) -> None:
    path = fresh(root, "inbox")
    inbox = path.parent / "chief-inbox"
    publish(inbox, "1700000000000-0a1b2c3d.json", {
        "event": "Stop", "launcher_sid": "a1b2c3d4e5f60718", "repo": "fleet-config", "number": 999,
        "agent": "claude", "ts": stamp(150)})
    publish(inbox, f"1700000000001-{V2_ID}.json", {
        "v": 2, "id": V2_ID, "kind": "turn-end", "event": "Stop", "launcher_sid": "c1b2c3d4e5f60718",
        "repo": "fleet-config", "number": 1455, "agent": "claude", "ts": stamp(150), "dispatch_id": "d1",
        "excerpt": "Done.", "excerpt_source": "payload"})
    publish(inbox, "1700000000002-2b3c4d5e6f708192a3b4c5d6e7f80910.json", {
        "v": 2, "kind": "cap-raised", "event": "CapRaised", "old": 2, "new": 3, "ts": stamp(30)})
    publish(inbox, f"1700000000003-{ODD_ID}.json", {"v": 2, "kind": "reminder", "ts": stamp(30)})
    timed = seed(path, "2026-12-03T03:00:00Z")
    job = seed(path, f"after-job:{JOB}", ref="app-launcher#7")
    reminders.fire(path, NOW, {JOB: [run_at(5, "r1", "failed")]})
    check(co.count_pending(inbox) == 6, "count_pending: a reminder counts like every kind (6 of 6)")

    code, out = run_cli(inbox, "inbox")
    lines = out.rstrip("\n").splitlines()
    check(code == 0 and lines[0] == "INBOX=events n=6 reoffered=0 dropped=0", f"inbox: header counts all six ({lines[:1]})")
    at = lines.index(f"- reminder fleet-config#9 when=2026-12-03T03:00:00Z kind=reminder id={timed} dispatch=-")
    check(lines[at + 1] == "  note: check the smoke result" and not lines[at + 2].startswith("  "),
          f"inbox: a time reminder renders its ref, when and note ({lines[at:at + 3]})")
    at = lines.index(f"- reminder app-launcher#7 when=after-job:{JOB} kind=reminder id={job} dispatch=-")
    check(lines[at + 2] == f"  job={JOB} run=r1 outcome=failed", f"inbox: an after-job one adds its run ({lines[at:at + 3]})")
    check(f"- reminder - when=- kind=reminder id={ODD_ID} dispatch=-" in lines, "inbox: missing fields read '-' and still deliver")
    check("- fleet-config#999: turn ended (claude) sid=a1b2c3d4 age=2m kind=? id=0a1b2c3d dispatch=-" in lines
          and f"- fleet-config#1455: turn ended (claude) sid=c1b2c3d4 age=2m kind=turn-end id={V2_ID} dispatch=d1" in lines
          and any(line.startswith("- worker cap raised old=2 new=3 kind=cap-raised") for line in lines),
          "inbox: v1, v2 and cap-raised lines are unchanged beside it")
    ids = next(line for line in lines if line.startswith("ACK=")).split()[2:]
    code, out = run_cli(inbox, "ack", *ids)
    check(code == 0 and "ACKED=6" in out and co.count_pending(inbox) == 0, f"ack: reminders retire like any kind ({out!r})")


tmp = Path(tempfile.mkdtemp(prefix="chief_reminders_"))
try:
    for part in (check_add, check_plan_file, check_time, check_after_job, check_failures, check_race, check_inbox):
        part(tmp)
finally:
    remove_dir(tmp)

_h.report_and_exit("test_chief_reminders")
