"""`chief_ops.py queue` / `file-queue` / `plan tail`: placement, refusals and the one-filing rule.

Drives the real CLI (`co.main`) against a temp `CLAUDE_HOOKS_STATE_DIR` with `gh` faked, so no
network and never the live plan.

Run: this repo's `.venv` Python on `tests/unit/chief_ops/test_file_queue.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from _suite import _h, check, co  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

# isort: split
import chief_plan  # noqa: E402
from chief import file_queue  # noqa: E402

ISSUES = {
    ("app-a", 1): {"state": "OPEN", "title": "first"},
    ("app-b", 2): {"state": "OPEN", "title": "second"},
    ("app-a", 3): {"state": "CLOSED", "title": "done"},
    ("app-a", 4): {"state": "OPEN", "title": "a record", "labels": [{"name": "adr"}]},
    ("app-c", 77): {"state": "OPEN", "title": "freshly filed"},
}


def _state(repo, number, owner=None):
    found = ISSUES.get((repo, number))
    return {"labels": [], **found} if found else {"error": "no such issue"}


def run(root: Path, *argv: str) -> "tuple[int, str]":
    out, err = io.StringIO(), io.StringIO()
    env = {"CLAUDE_HOOKS_STATE_DIR": str(root)}
    with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch.object(file_queue.launcher, "fetch_issue_state", _state), \
            mock.patch.object(file_queue.admission, "_has_e2e", lambda repo, resolve: False):
        code = co.main(list(argv))
    return code, out.getvalue() + err.getvalue()


def order(root: Path) -> list:
    return [f"{row['repo']}{row['ref']}" for row in chief_plan.load(root / "chief-plan.json")["queue"]]


def seed(root: Path) -> None:
    """Three older rows: one with a long multi-part note, then a two-row tail chain."""
    plan = ["plan", "--plan-file", str(root / "chief-plan.json"), "add"]
    run(root, *plan, "app-z#10", "older", "--brief", __file__, "--note", "line one; " * 15)
    run(root, *plan, "app-t#20", "tail one", "--brief", __file__)
    run(root, *plan, "app-t#21", "tail two", "--brief", __file__)


def queue(root: Path, *argv: str) -> "tuple[int, str]":
    return run(root, "queue", *argv, "--plan-file", str(root / "chief-plan.json"))


def test_placement() -> None:
    root = Path(tempfile.mkdtemp())
    try:
        seed(root)
        code, out = queue(root, "app-a#1", "app-b#2", "--where", "back")
        check(code == 0 and order(root)[-2:] == ["app-a#1", "app-b#2"],
              f"with no anchor, back is the end, in the order given (got {order(root)})")
        rows = {f"{r['repo']}{r['ref']}": r for r in chief_plan.load(root / "chief-plan.json")["queue"]}
        brief = Path(rows["app-a#1"]["brief"])
        text = brief.read_text(encoding="utf-8")
        check("Issue: app-a#1." in text and "No plan gate" in text and "__" not in text.split("## This run")[1],
              "each row carries a rendered standard brief")
        check((rows["app-a#1"]["after"], rows["app-a#1"]["model"], rows["app-a#1"]["weight"])
              == ("no-lane:app-a", "sonnet", "light"), f"after, model and weight are set (got {rows['app-a#1']})")
        check("POSITION=4 of 5 queued" in out, f"the reply can quote each position (got {out!r})")

        check(run(root, "plan", "--plan-file", str(root / "chief-plan.json"), "tail", "app-t#20", "app-t#21")[0] == 0
              and file_queue.read_tail(root / "chief-plan.json") == ["app-t#20", "app-t#21"], "plan tail stores the anchor")
        for ref in ("app-a#1", "app-b#2"):
            run(root, "plan", "--plan-file", str(root / "chief-plan.json"), "remove", ref)
        brief.write_text("hand written\n", encoding="utf-8")
        code, out = queue(root, "app-a#1")
        check(order(root) == ["app-z#10", "app-a#1", "app-t#20", "app-t#21"],
              f"back is just before the first anchor row (got {order(root)})")
        check("source=existing" in out and brief.read_text(encoding="utf-8") == "hand written\n",
              "a brief the issue already has is kept")
        check(file_queue.back_index([{"repo": "app-t", "ref": "#21"}], ["app-t#20", "app-t#21"]) == 0,
              "the anchor holds when its first ref has left the queue")

        run(root, "plan", "--plan-file", str(root / "chief-plan.json"), "remove", "app-a#1")
        queue(root, "app-b#2", "app-a#1", "--where", "front")
        check(order(root)[:2] == ["app-b#2", "app-a#1"], f"front keeps the order given (got {order(root)})")
    finally:
        remove_dir(root)


def test_refusals() -> None:
    root = Path(tempfile.mkdtemp())
    try:
        seed(root)
        code, out = queue(root, "app-a#3", "app-a#9", "app-a#4", "app-z#10", "app-a#1")
        check(code == 1 and order(root)[-1] == "app-a#1" and len(order(root)) == 4,
              f"only the good ref is queued, and the run says so by exit code (got {order(root)})")
        for ref, reason in (("app-a#3", "issue-closed"), ("app-a#9", "issue-unread"), ("app-a#4", "record (adr)"),
                            ("app-z#10", "already-on-plan")):
            check(f"QUEUE_REFUSED={ref} reason={reason}" in out, f"{ref} is reported as {reason} (got {out!r})")

        (root / "chief-plan-tail.json").write_text("{not json", encoding="utf-8")
        before = order(root)
        code, out = queue(root, "app-b#2")
        check(code != 0 and order(root) == before and "tail anchor unknown" in out,
              f"an unreadable anchor queues nothing (got {out!r})")
    finally:
        remove_dir(root)


def test_file_queue() -> None:
    root = Path(tempfile.mkdtemp())
    calls = []

    def gh(args, **_kw):
        calls.append(args[:2])
        stdout = {"create": "https://github.com/o/app-c/issues/77\n", "list": "bug\n"}.get(args[1], "")
        return subprocess.CompletedProcess(args, 0, stdout, "")

    try:
        seed(root)
        body = root / "body.md"
        body.write_text("why\n", encoding="utf-8")
        extra = root / "extra.md"
        extra.write_text("Only the settings page.\n", encoding="utf-8")
        argv = ["file-queue", "app-c", "--title", "t", "--body-file", str(body), "--label", "enhancement",
                "--model", "opus", "--plan-file", str(root / "chief-plan.json")]
        with mock.patch.object(file_queue.git_run, "run_gh", gh):
            code, out = run(root, *argv, "--brief-extra", str(extra), "--where", "front")
            check(code == 0 and order(root)[0] == "app-c#77" and "ISSUE=app-c#77" in out and "POSITION=1 of" in out,
                  f"one command files, briefs, queues and places (got {out!r})")
            check(["label", "create"] in calls, "a missing type label is created")
            text = (root / file_queue.BRIEF_DIRNAME / "app-c-77.md").read_text(encoding="utf-8")
            check("Only the settings page." in text, "the extra text reaches the brief")

            before = order(root)
            code, out = run(root, *argv, "--where", "only")
            check(code == 0 and order(root) == before and "not-queued" in out, "only files without queueing")

            code, out = run(root, *argv)  # app-c#77 is already on the plan: the filing is not repeated
            check(code == 1 and "TRY=chief_ops.py queue app-c#77" in out, f"a failed queue says how (got {out!r})")

            filed = sum(c == ["issue", "create"] for c in calls)
            (root / "chief-plan-tail.json").write_text("[]", encoding="utf-8")
            code, out = run(root, *argv)
            check(code != 0 and sum(c == ["issue", "create"] for c in calls) == filed,
                  "an unreadable anchor refuses before the issue exists")
    finally:
        remove_dir(root)


if __name__ == "__main__":
    test_placement()
    test_refusals()
    test_file_queue()
    _h.report_and_exit("test_file_queue")
