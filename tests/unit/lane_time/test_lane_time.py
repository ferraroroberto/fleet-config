"""Tests for the lane-time measure (fleet-config#2786), on fixture transcripts and records in a temp folder.

Covers: overlapping work counted once and a wait counted as the run it waits on; a background gate that
never reports its end having an unknown duration; recorded gate outcomes attributed by checkout hash; phase
history and saved gate logs; an unreadable source reported as unknown, never as zero; the public form
carrying no path or session id; and no lane at all giving exit 3.

Run: `.venv/Scripts/python.exe tests/unit/lane_time/test_lane_time.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from lane_log.store import checkout_key  # noqa: E402
from lane_time import ci, cli, evidence, render, transcript  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

tmp = Path(tempfile.mkdtemp(prefix="lane_time_test_"))
T0 = datetime(2026, 1, 4, 10, 0, tzinfo=timezone.utc)
SESSION = "11111111-2222-3333-4444-555555555555"


def at(minutes: float) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def use(minutes: float, call_id: str, name: str, **args: str) -> dict:
    return {"type": "assistant", "timestamp": at(minutes),
            "message": {"content": [{"type": "tool_use", "id": call_id, "name": name, "input": args}]}}


def result(minutes: float, call_id: str, text: str = "ok") -> dict:
    return {"type": "user", "timestamp": at(minutes),
            "message": {"content": [{"type": "tool_result", "tool_use_id": call_id, "content": text}]}}


def write_jsonl(path: Path, rows: list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


# Dated before the files are written: a transcript older than the window is never read.
# A 40-minute lane: 2 min model, a 10-minute background gate waited on by a sleep (with an edit after),
# then a background gate that never reports back, then the merge.
ROWS = [
    {"type": "user", "timestamp": at(0), "message": {"content": "/issue-start 7"},
     "pad": "x" * transcript.MIN_BYTES},
    use(2, "g1", "Bash", command="python skills/_lib/gate_evidence.py run --label gate -- py t.py"),
    result(2.1, "g1", "Command running in background with ID: bg1."),
    use(2.1, "w1", "Bash", command="sleep 600"),
    result(12, "w1", "PORT_GUARD=ok waited=90s"),
    {"type": "queue-operation", "timestamp": at(12), "content": "<task-id>bg1</task-id> done"},
    use(13, "e1", "Edit", file_path="a.py"),
    result(14, "e1"),
    use(15, "g2", "Bash", command="python tests/run_acceptance.py"),
    result(15.1, "g2", "Command running in background with ID: bg2."),
    use(39, "m1", "Bash", command="gh pr merge 8 --squash"),
    result(40, "m1"),
]
projects = tmp / "projects"
path = write_jsonl(projects / "C--automation-demo-wt-7" / f"{SESSION}.jsonl", ROWS)

lane = transcript.read_lane(str(path), 0, T0.timestamp() + 3600)
minutes = {k: round(v / 60, 1) for k, v in lane["out"].items()}
check(round(sum(minutes.values()), 1) == 40.0, "every moment has one activity")
check(minutes["gate"] >= 9.9, "a wait counts as the background gate it waits on")
check([None if s is None else round(s / 60) for s in lane["gates"]] == [10, None],
      "a gate that never ended has no duration")
check(lane["why"] == ["edit"], "the second gate ran after an edit")
check((lane["merged"], lane["issue"], lane["guard"]) == (True, 7, [90]), "merge, issue and queue wait are read")
check(transcript.classify("py gate_evidence.py run --label red -- pytest") == "tests",
      "a red-first run is a targeted test, not a gate")
check(transcript.classify("cat <<'E'\ngh pr checks\nE") == None, "a heredoc body is not a command")

repos_root = tmp / "repos"
state = tmp / "state"
keys = evidence.checkout_repos(repos_root, ["demo"], [("demo", 7)])
write_jsonl(state / "lane-events.jsonl", [
    {"kind": "gate", "label": "gate", "exit": 1, "ts": at(5), "checkout_key": checkout_key(repos_root / "demo-wt-7")},
    {"kind": "gate", "label": "gate", "exit": 0, "ts": at(9), "checkout_key": "elsewhere"},
])
events = evidence.gate_events(state / "lane-events.jsonl", 0, T0.timestamp() + 3600, keys)
check([r["repo"] for r in events["runs"]] == ["demo", None], "a recorded gate finds its repo by checkout hash")
check(evidence.gate_events(tmp / "missing", 0, 1, {}) == None, "an unreadable record is None")

history = repos_root / "demo" / "webapp" / "verify-progress-history.log"
history.parent.mkdir(parents=True)
stamp = T0.astimezone().strftime("%Y-%m-%d %H:%M:%S")
history.write_text(f"verify-before-ship run started {stamp}\n[00:00:00 +0.0s] ==> phase: pytest e2e (3 workers)\n"
                   "DONE tests/e2e/test_a.py::test_one[chromium] (12.5s)\n"
                   "[00:02:00 +120.0s] e2e browser phase ended\n", encoding="utf-8")
phases = evidence.phase_history(history, T0.timestamp() - 60, T0.timestamp() + 60)
check(phases["phases"] == {"pytest e2e": [120]}, "phase seconds come from the stamps")
check(phases["tests"] == {"tests/e2e/test_a.py::test_one": [12.5]}, "a parametrised test is one test")

logs = tmp / "logs" / "session" / "scratchpad"
logs.mkdir(parents=True)
(logs / "gate.log").write_text("<root>\\automation\\demo-wt-7\n3 passed in 8.50s\nGATE-RESULT: PASS\n" + "." * 2000,
                               encoding="utf-8")
saved = evidence.gate_logs(tmp / "logs", ["demo"], 0, 10 ** 11)
check(saved["longest"] == {"demo": [8.5]}, "a saved passing log gives its longest test phase")
check(ci.ci_runs(tmp / "nowhere", 0, 1) == None, "CI that cannot be asked is unknown")


def run(*extra: str) -> tuple:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(["--since", at(-60), "--until", at(60), "--no-ci", "--workers", "1",
                         "--repos-root", str(repos_root), "--logs-root", str(tmp / "no-logs"),
                         "--state", str(state), "--transcripts", str(projects), *extra])
    return code, out.getvalue()


code, text = run("--out", str(tmp / "report"))
check(code == 0, "a report with lanes exits 0")
check(("Unit ledger (fleet-config): unknown." in text, "Saved gate logs: unknown." in text) == (True, True),
      "a missing ledger and log folder are unknown")
check("| demo | unknown | unknown |" in text, "CI not asked is unknown, not zero")
check(SESSION in (tmp / "report" / "raw.json").read_text("utf-8"), "the raw data keeps the session id")
check(render.redact(f"C:\\Users\\sample\\x.log ~/.claude/y {SESSION} p90 10 / 20") == "<path> <path> <id> p90 10 / 20",
      "the public form drops paths and ids")
check((lambda c, t: (c, "every lane number is unknown" in t))(
    *run("--repos", "absent", "--public")) == (3, True),
      "no lane at all is exit 3 and unknown")

remove_dir(tmp)
_h.report_and_exit("test_lane_time")
