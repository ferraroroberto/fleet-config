"""Tests for `ui_proof judge` (skills/_lib/ui_proof/judge.py), the proof judge before merge.

Against real temp repos, with the launcher's judge route replaced by fakes so no
network or model is touched: no verdict on the current page blocks; a doubt
blocks with its text and passes once the page is fixed and judged `ok`; a page
rebuilt after a verdict needs judging again; `not_judged` (launcher down, an
HTTP error, an odd answer) passes and never reads as `ok`; the third doubt
round passes as `doubt-unresolved`; a disputed doubt passes with its evidence;
an unreadable record is `unknown`; a worktree lane's page and record reach the
primary's `.proof/`.

The merge gate's reading of the record (never judged or a doubt refuses, `ok`
and `not_judged` pass, an unreadable record is `GATE=unknown`) is here too.

Run: `.venv/Scripts/python.exe tests/web_review/test_ui_proof_judge.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import json
import shutil
import sys
import urllib.error
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from git_run import run_git  # noqa: E402
from ui_proof import judge, merge_gate, store  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402

_h = CheckHarness()
check = _h.check

PR, ISSUE = 7, 41
TRUNCATED = "the Save button's label is cut to 'Sa…' on phone"
UX_CLAUDE_MD = "# Project\n\n## UX surface\n- design spec applies: yes\n- paths:\n  - app/static/**/*.css\n"


def git(repo: Path, *args: str) -> None:
    res = run_git(["-C", str(repo), *args])
    assert res.returncode == 0, f"git {args}: {res.stderr}"


def write_page(repo: Path, body: str, issue=ISSUE) -> Path:
    folder = repo / ".proof" / str(PR)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(f"<html>{body}</html>", encoding="utf-8")
    index = repo / ".proof" / "index.json"
    index.write_text(json.dumps({str(PR): {"issue": issue} if issue else {}}), encoding="utf-8")
    return folder


class Launcher:
    """The judge route's stand-in: hands back the queued replies (or raises them), recording each call."""

    def __init__(self, *replies) -> None:
        self.replies, self.calls = list(replies), []

    def __call__(self, repo_name, pr, issue, base_url):
        self.calls.append((repo_name, pr, issue))
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def doubt(*doubts):
    return {"state": "doubt", "verdict": {"state": "doubt", "doubts": list(doubts)}}


OK = {"state": "ok", "verdict": {"state": "ok", "summary": "all met"}}
NO_PUBLISH = lambda repo, pr: []  # noqa: E731 -- the primary-only cases publish to themselves


def judged(repo: Path, launcher, issue=None):
    code, lines = judge.run(repo, "widget", PR, issue, ask=launcher, publish=NO_PUBLISH)
    return code, lines, dict(line.split("=", 1) for line in lines if "=" in line)


repo = init_repo(empty_commit=True)
ux = None
wt_parent = Path(str(repo) + "-wts")
try:
    folder = write_page(repo, "Sa…")

    # No verdict on the page yet: the gate refuses until the judge has run.
    reading = judge.evaluate(folder)
    check(reading.state == "not_run" and reading.blocks and not reading.unknown,
          f"a page never judged blocks as not_run — got {reading}")

    # The truncated label: refused with the doubt's text, the issue taken from the index row.
    launcher = Launcher(doubt(TRUNCATED))
    code, lines, out = judged(repo, launcher)
    check(code == 1 and out["JUDGE"] == "doubt" and f"DOUBT={TRUNCATED}" in lines and out["JUDGE_ROUNDS"] == "1/3" and "NEXT" in out,
          f"a doubt is refused with its text — got {code} {lines}")
    check(launcher.calls == [("widget", PR, ISSUE)], f"the issue comes from the index row — got {launcher.calls}")
    reading = judge.evaluate(folder)
    check(reading.blocks and reading.state == "doubt", f"the gate refuses the doubted page — got {reading}")

    # The lane fixes the label and rebuilds: the old verdict no longer covers the page.
    write_page(repo, "Save")
    reading = judge.evaluate(folder)
    check(reading.blocks and reading.state == "not_run" and "page changed" in reading.lines[1],
          f"a rebuilt page needs judging again — got {reading}")
    code, lines, out = judged(repo, Launcher(OK))
    check(code == 0 and out["JUDGE"] == "ok", f"the fixed page is judged ok — got {code} {lines}")
    reading = judge.evaluate(folder)
    check(not reading.blocks and reading.lines == ["JUDGE=ok"], f"the gate passes an ok page — got {reading}")
    rounds = judge.load_rounds(folder)
    check([r["state"] for r in rounds] == ["doubt", "ok"] and rounds[0]["page_sha256"] != rounds[1]["page_sha256"]
          and all(r["issue"] == ISSUE and r["utc"] for r in rounds),
          f"each round is kept, bound to the page it judged — got {rounds}")

    # not_judged passes, shown as itself with its reason, never as ok.
    for failure, why in ((urllib.error.URLError("refused"), "could not be reached"),
                         (urllib.error.HTTPError("u", 500, "x", {}, None), "HTTP 500"),
                         ({"state": "maybe"}, "state 'maybe'")):
        code, lines, out = judged(repo, Launcher(failure))
        reading = judge.evaluate(folder)
        check(code == 0 and out["JUDGE"] == "not_judged" and why in out["JUDGE_REASON"]
              and not reading.blocks and reading.state == "not_judged" and "JUDGE=ok" not in reading.lines,
              f"{why}: not_judged passes and is never ok — got {code} {lines}")
    code, lines, out = judged(repo, Launcher({"state": "not_judged", "verdict": {"reason": "hub down"}}))
    check(out["JUDGE_REASON"] == "hub down", f"the launcher's own reason is kept — got {lines}")

    # The cap: the third doubt round lets the merge through, the doubt still shown.
    shutil.rmtree(folder)
    folder = write_page(repo, "Sa…")
    for n in (1, 2):
        code, lines, out = judged(repo, Launcher(doubt(TRUNCATED)))
        check(code == 1 and out["JUDGE_ROUNDS"] == f"{n}/3", f"doubt round {n} refuses — got {code} {lines}")
    code, lines, out = judged(repo, Launcher(doubt(TRUNCATED)))
    check(code == 0 and out["JUDGE"] == "doubt-unresolved" and f"DOUBT={TRUNCATED}" in lines,
          f"the third doubt passes as doubt-unresolved — got {code} {lines}")
    check(not judge.evaluate(folder).blocks, "the gate lets doubt-unresolved through")

    # A disputed doubt: evidence recorded, the gate passes it; nothing to dispute after an ok.
    shutil.rmtree(folder)
    folder = write_page(repo, "Sa…")
    judged(repo, Launcher(doubt(TRUNCATED)))
    code, lines = judge.dispute(repo, PR, "  scrollWidth 48 == clientWidth 48:\n not clipped ")
    reading = judge.evaluate(folder)
    check(code == 0 and lines[0] == "JUDGE=disputed" and not reading.blocks
          and reading.lines[1] == "JUDGE_EVIDENCE=scrollWidth 48 == clientWidth 48: not clipped",
          f"a disputed doubt passes with its evidence — got {code} {lines} {reading}")
    code, lines = judge.dispute(repo, PR, "again")
    check(code == 2 and lines[0] == "JUDGE=not_disputed", f"only a doubt can be disputed — got {code} {lines}")
    judged(repo, Launcher(doubt(TRUNCATED)))
    code, lines = judge.dispute(repo, PR, "   ")
    check(code == 2 and "empty" in lines[1], f"empty evidence is refused — got {code} {lines}")

    # Bad calls and an unreadable record.
    write_page(repo, "Sa…", issue=None)
    code, lines, out = judged(repo, Launcher())
    check(code == 2 and "--issue" in out["REASON"], f"no issue anywhere is a bad call — got {code} {lines}")
    code, lines, out = judged(repo, Launcher(OK), issue=ISSUE)
    check(code == 0 and out["JUDGE"] == "ok", f"--issue supplies it — got {code} {lines}")
    (folder / judge.RECORD_NAME).write_text("{not json", encoding="utf-8")
    reading = judge.evaluate(folder)
    check(reading.unknown and reading.lines[0] == "JUDGE=unknown", f"an unreadable record is unknown — got {reading}")
    code, lines = judge.run(repo, "widget", 99, ISSUE, ask=Launcher(), publish=NO_PUBLISH)
    check(code == 2 and "run `ui_proof build` first" in lines[1], f"no page is a bad call — got {code} {lines}")

    # The merge gate reads the record once the page is there: never judged or a doubt refuses,
    # ok and not_judged pass, an unreadable record is unknown.
    ux = init_repo(empty_commit=False)
    for rel, text in (("CLAUDE.md", UX_CLAUDE_MD), (".gitignore", ".proof/\n")):
        (ux / rel).write_text(text, encoding="utf-8")
    git(ux, "add", "-A")
    git(ux, "commit", "-q", "-m", "base")
    git(ux, "remote", "add", "origin", "https://github.com/acme/widget.git")
    git(ux, "update-ref", "refs/remotes/origin/main", "main")
    git(ux, "checkout", "-q", "-b", "feat/x")
    (ux / "app" / "static").mkdir(parents=True)
    (ux / "app" / "static" / "view.css").write_text("a{}\n", encoding="utf-8")
    git(ux, "add", "-A")
    git(ux, "commit", "-q", "-m", "view")
    ux_page = write_page(ux, "Sa…")
    pr_info = lambda selector, slug: {"number": PR, "headRefName": "feat/x", "baseRefName": "main"}  # noqa: E731

    def gate_out(*states: str):
        if states:
            rounds = [{"state": s, "page_sha256": judge.page_sha(ux_page), "doubts": [TRUNCATED] if s == "doubt" else []}
                      for s in states]
            (ux_page / judge.RECORD_NAME).write_text(json.dumps({"rounds": rounds}), encoding="utf-8")
        code, lines = merge_gate.run(ux, str(PR), None, pr_info, lambda n, s: None)
        return code, dict(line.split("=", 1) for line in lines if "=" in line)

    code, out = gate_out()
    check(code == 1 and out["GATE"] == "refuse" and out["JUDGE"] == "not_run" and f"ui_proof judge . --pr {PR}" in out["NEED"],
          f"gate: a page never judged is refused — got {code} {out}")
    code, out = gate_out("doubt")
    check(code == 1 and out["JUDGE"] == "doubt" and out["DOUBT"] == TRUNCATED and "--dispute" in out["NEED"],
          f"gate: a doubt refuses the merge, quoting it — got {code} {out}")
    code, out = gate_out("doubt", "ok")
    check(code == 0 and out["GATE"] == "pass" and out["JUDGE"] == "ok", f"gate: ok passes — got {code} {out}")
    code, out = gate_out("not_judged")
    check(code == 0 and out["JUDGE"] == "not_judged", f"gate: not_judged passes as itself — got {code} {out}")
    (ux_page / judge.RECORD_NAME).write_text("{", encoding="utf-8")
    code, out = gate_out()
    check(code == 3 and out["GATE"] == "unknown" and out["JUDGE"] == "unknown",
          f"gate: an unreadable record is unknown — got {code} {out}")

    # A worktree lane: the page is published to the primary first, the record written to both.
    shutil.rmtree(repo / ".proof")
    wt = wt_parent / "wt"
    git(repo, "worktree", "add", "-q", "-b", "feat/x", str(wt))
    write_page(wt, "Save")
    code, lines = judge.run(wt, "widget", PR, None, ask=Launcher(OK))
    primary = repo / ".proof" / str(PR)
    check(code == 0 and any(line.startswith("PUBLISHED=") for line in lines)
          and (primary / "index.html").is_file() and judge.evaluate(primary).lines == ["JUDGE=ok"]
          and judge.evaluate(wt / ".proof" / str(PR)).lines == ["JUDGE=ok"]
          and store.index_row(repo, PR).get("issue") == ISSUE,
          f"a worktree's page and record reach the primary — got {code} {lines}")
finally:
    shutil.rmtree(wt_parent, ignore_errors=True)
    run_git(["-C", str(repo), "worktree", "prune"])
    shutil.rmtree(repo, ignore_errors=True)
    if ux is not None:
        shutil.rmtree(ux, ignore_errors=True)


_h.report_and_exit("ui_proof_judge")
