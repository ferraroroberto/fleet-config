"""Tests for the per-lane speed and outcome log (fleet-config#2476), against a throwaway state folder.

Covers: gate reds and steers counted only for the lane's own repo, branch, session and time window; a merged
lane's row (minutes, agent and model from the chief's dispatch mark, `unknown` without one) written by
`active_issue.py remove`; a logging problem never failing the remove; the by-model summary with counts and
medians; and the public-repo filter, with an unreadable repo list reported as its own state.

Run: `.venv/Scripts/python.exe tests/unit/lane_log/test_lane_log.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

tmp = Path(tempfile.mkdtemp(prefix="lane_log_test_"))
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(tmp)
os.environ.pop("APP_LAUNCHER_SESSION_ID", None)

import active_issue  # noqa: E402
import chief_managed  # noqa: E402
from chief.dispatch import lane_agent  # noqa: E402
from lane_log import cli, record, report, store  # noqa: E402

# GitHub as the lane log sees it: the merged PRs of a branch and the issue's state.
github = {"prs": [{"mergedAt": "2999-01-01T00:00:00Z"}], "state": "CLOSED"}
record._gh_json = lambda args: github["prs"] if args[0] == "pr" else {"state": github["state"]}
active_issue.git_run.origin_slug = lambda path, **_: "owner/demo-repo"

START = datetime.now(timezone.utc) - timedelta(minutes=90)
END = START + timedelta(minutes=45)


def at(minutes: float) -> datetime:
    return START + timedelta(minutes=minutes)


def run_quiet(argv, entry):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = entry(argv)
    return rc, out.getvalue()


try:
    # ---- counting ----
    marker = {"repo": "demo", "number": 7, "branch": "feat/7-x", "checkout_key": "k7", "started_at": store.iso_z(START),
              "owner_session_id": "sid-a"}
    def gate(minute: float, exit_code: int, key: str = "k7", label: str = "gate"):
        return {"ts": store.iso_z(at(minute)), "kind": "gate", "checkout_key": key, "label": label, "exit": exit_code}

    def steer(minute: float, sid: str):
        return {"ts": store.iso_z(at(minute)), "kind": "steer", "sid": sid}

    events = [gate(5, 1), gate(15, 0), gate(8, 2), gate(9, 1, key="other"), gate(9, 1, label="red"),
              gate(-5, 1), steer(20, "sid-a"), steer(21, "sid-b"), steer(-1, "sid-a")]
    counts = store.count_events(events, marker, END)
    check(counts == {"gate_reds": 2, "steers": 1},
          f"only this lane's non-zero gate runs and its own session's steers in the window count (got {counts})")
    no_sid = store.count_events(events, {**marker, "owner_session_id": None}, END)
    check(no_sid["steers"] is None, "a lane with no known session has unknown steers, not zero")
    check(store.count_events(events, {**marker, "checkout_key": None}, END)["gate_reds"] is None,
          "a marker with no working-tree key has unknown gate reds, not zero")

    # ---- rows ----
    dispatch = {"agent": "antigravity", "model": "agy:gemini-4-neon"}
    row = store.build_row(marker, dispatch, events, "merged", END)
    check((row["agent"], row["model"], row["minutes"], row["gate_reds"], row["steers"], row["outcome"])
          == ("antigravity", "agy:gemini-4-neon", 45.0, 2, 1, "merged"), f"row built from marker, mark, events ({row})")
    check(set(row) == {"ts", "repo", "issue", "agent", "model", "minutes", "outcome", "gate_reds", "steers"},
          "a row holds only refs, counts, model ids and timestamps")
    bare = store.build_row(marker, None, [], "merged", END)
    check((bare["agent"], bare["model"]) == ("unknown", "unknown"), "no dispatch mark -> unknown, not a guess")
    for bad, why in (({**marker, "started_at": None}, "no start time"), ):
        try:
            store.build_row(bad, None, [], "merged", END)
            check(False, f"{why} raises ValueError")
        except ValueError:
            check(True, f"{why} raises ValueError")
    try:
        store.build_row(marker, None, [], "abandoned", END)
        check(False, "an unknown outcome raises ValueError")
    except ValueError:
        check(True, "an unknown outcome raises ValueError")

    check([lane_agent(m) for m in (None, "opus", "agy:gemini-4-neon", "codex:luna-5", "grok:grok-4.5")]
          == ["claude", "claude", "antigravity", "codex", "grok"], "lane_agent maps the launcher prefix to its agent")

    # ---- steer logging from `chief_ops say` ----
    from chief import commands as chief_commands
    chief_commands._log_steer("sid-say")
    check(any(e.get("sid") == "sid-say" for e in store.read_rows(store.events_file())),
          "a delivered steer is logged against the lane's session")
    os.remove(store.events_file())

    # ---- event writers ----
    store.record_gate(tmp, "gate", 1)
    store.record_steer("sid-z")
    written = store.read_rows(store.events_file())
    check([r["kind"] for r in written] == ["gate", "steer"], "gate and steer events land in the events file")
    try:
        store.record_steer(" ")
        check(False, "an empty sid is refused")
    except ValueError:
        check(True, "an empty sid is refused")
    old = {"ts": store.iso_z(datetime.now(timezone.utc) - timedelta(days=40)), "kind": "steer", "sid": "old"}
    store._append(store.events_file(), old, 10, timedelta(days=store.EVENT_MAX_AGE_DAYS), datetime.now(timezone.utc))
    check(all(r.get("sid") != "old" for r in store.read_rows(store.events_file())),
          "an event older than the age bound is dropped on the next write")
    os.remove(store.events_file())

    # ---- active_issue remove writes the row ----
    work = tmp / "demo-repo"
    work.mkdir()
    os.environ["APP_LAUNCHER_SESSION_ID"] = "sid-merge"
    active_issue.add_marker(work, 11, "feat/11-z")
    os.environ.pop("APP_LAUNCHER_SESSION_ID")
    chief_managed.mark("sid-merge", "demo-repo", 11, agent="claude", model="opus")
    store.record_gate(work, "gate", 1)
    store.record_gate(work, "gate", 0)
    store.record_steer("sid-merge")
    rc, out = run_quiet(["remove", str(work), "11"], active_issue.main)
    rows = store.read_rows(store.log_file())
    check(rc == 0 and "ACTIVE_ISSUE=removed" in out and len(rows) == 1, f"remove succeeds and logs one row ({out!r})")
    row = rows[0] if rows else {}
    check((row.get("repo"), row.get("issue"), row.get("agent"), row.get("model"), row.get("gate_reds"),
           row.get("steers")) == ("demo-repo", 11, "claude", "opus", 1, 1),
          f"the row carries the dispatch mark, the red and the steer ({row})")
    rc, out = run_quiet(["remove", str(work), "11"], active_issue.main)
    check("ACTIVE_ISSUE=absent" in out and len(store.read_rows(store.log_file())) == 1,
          "a second remove is idempotent and logs nothing more")

    # a log that cannot be written never fails the remove
    active_issue.add_marker(work, 12, "feat/12-w")
    store.log_file().unlink()
    store.log_file().mkdir()
    with contextlib.redirect_stderr(io.StringIO()):
        rc, out = run_quiet(["remove", str(work), "12"], active_issue.main)
    check(rc == 0 and "ACTIVE_ISSUE=removed" in out, "an unwritable log does not fail the remove")
    shutil.rmtree(store.log_file())

    def last_row():
        return store.read_rows(store.log_file())[-1]

    github.update(prs=[], state="CLOSED")
    active_issue.add_marker(work, 13, "feat/13-gone")
    run_quiet(["remove", str(work), "13"], active_issue.main)
    check(last_row()["outcome"] == "closed-no-pr", "a lane closed with no merged PR is not a merge")

    # ---- outcomes: the pull request decides a merge, not the issue's state ----
    lane = {**marker, "slug": "owner/demo"}
    for prs, state, want in (([{"mergedAt": store.iso_z(at(30))}], "CLOSED", "merged"),
                             ([], "CLOSED", "closed-no-pr"),
                             ([{"mergedAt": store.iso_z(at(-30))}], "CLOSED", "closed-no-pr"),
                             ([], "OPEN", "stopped"),
                             (None, "CLOSED", "unknown"),
                             ([], None, "unknown")):
        github.update(prs=prs, state=state)
        check(record.lane_outcome(lane) == want, f"{prs} with issue {state} -> {want}")

    github.update(prs=[], state="OPEN")
    os.environ["APP_LAUNCHER_SESSION_ID"] = "sid-quota"
    run_quiet(["add", str(work), "14", "feat/14-q"], active_issue.main)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        chief_commands._log_stopped_lanes("sid-quota", "quota")
    check((last_row()["issue"], last_row()["outcome"], last_row().get("reason")) == (14, "stopped", "quota")
          and "LANE_LOG=stopped" in out.getvalue(), f"a stopped unfinished lane gets a row ({out.getvalue()!r})")
    before = len(store.read_rows(store.log_file()))
    chief_commands._log_stopped_lanes("sid-quota", None)
    check(len(store.read_rows(store.log_file())) == before, "stopping it again logs nothing more")

    run_quiet(["add", str(work), "15", "feat/15-r"], active_issue.main)
    os.environ["APP_LAUNCHER_SESSION_ID"] = "sid-next"
    run_quiet(["add", str(work), "15", "feat/15-r"], active_issue.main)
    os.environ.pop("APP_LAUNCHER_SESSION_ID")
    check((last_row()["issue"], last_row()["outcome"], last_row().get("reason")) == (15, "stopped", "replaced"),
          "a session taking over an issue logs the earlier lane as stopped")

    # ---- summary ----
    now = datetime.now(timezone.utc)

    def log_row(repo, agent, model, minutes, reds, steers, days_ago=1):
        return {"ts": store.iso_z(now - timedelta(days=days_ago)), "repo": repo, "issue": 1, "agent": agent,
                "model": model, "minutes": minutes, "outcome": "merged", "gate_reds": reds, "steers": steers}

    rows = [log_row("pub", "claude", "opus", 30, 0, 0), log_row("pub", "claude", "opus", 50, 2, 1),
            log_row("pub", "claude", "opus", 40, 1, 0), log_row("pub", "antigravity", "agy:gemini-4-neon", 20, 0, 2),
            log_row("pub", "claude", "opus", 99, 9, 9, days_ago=20),
            log_row("secret-repo", "claude", "opus", 10, 0, 0)]
    since = now - timedelta(days=7)
    kept = report.rows_since(rows, since, {"pub"})
    entries = report.summarize(kept)
    unfinished = [{**rows[0], "outcome": "stopped", "minutes": 900},
                  {**rows[0], "outcome": "closed-no-pr", "minutes": 1}]
    mixed = next(e for e in report.summarize(rows[:3] + unfinished) if e["model"] == "claude / opus")
    check((mixed["merged"], mixed["stopped"], mixed["closed_no_pr"], mixed["median_minutes"]) == (3, 1, 1, "40"),
          f"only merged rows count as merges or enter the medians ({mixed})")
    check(len(kept) == 4, "rows outside the window or on a non-public repo are left out")
    opus = next(e for e in entries if e["model"] == "claude / opus")
    check((opus["merged"], opus["median_minutes"], opus["median_gate_reds"], opus["median_steers"])
          == (3, "40", "1", "0"), f"counts and medians per model ({opus})")
    check(entries[0]["model"] == "claude / opus", "most lanes first")
    text = report.render(entries, since, now)
    check("claude / opus | 3 | 0 | 0 | 0 | 40 | 1 | 0 |" in text and "secret-repo" not in text and "pub" not in text.replace("public", ""),
          "the table names no repo")
    check("No lanes in the window" in report.render([], since, now), "an empty window says so")

    for r in rows:
        store.append_log_row(r)
    repos_file = tmp / "public-repos.txt"
    repos_file.write_text("pub\n", encoding="utf-8")
    since_day = (now - timedelta(days=7)).date().isoformat()
    rc, out = run_quiet(["summary", "--since", since_day, "--public-repos-file", str(repos_file)], cli.main)
    check(rc == 0 and "claude / opus | 3 |" in out and "secret-repo" not in out, "the CLI prints the by-model table")
    for bad in (str(tmp / "missing.txt"), os.devnull):
        rc, out = run_quiet(["summary", "--since", since_day, "--public-repos-file", bad], cli.main)
        check(rc == 3 and out.startswith("LANE_SUMMARY=unknown"),
              "an unreadable or empty public list is unknown, never an empty table")
    rc, out = run_quiet(["summary", "--since", "yesterday", "--public-repos-file", str(repos_file)], cli.main)
    check(rc == 2 and "LANE_SUMMARY=unknown" in out, "a bad --since is unknown, never a guess")
finally:
    remove_dir(tmp)

_h.report_and_exit("test_lane_log")
