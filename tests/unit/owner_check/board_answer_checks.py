"""Checks that the owner answers on the Board only, run by `test_owner_check.py`.

A step that sends the owner to GitHub to answer is refused before any write, and
`note` posts the Board note of a still-pending item without clearing it.
"""

from __future__ import annotations

from typing import Any, Callable, List

from owner_check import block, repair

_ISSUE = "https://github.com/ferraroroberto/demo/issues/7"
_EXPECT = ["--expect", "the chief records the chosen time"]
_BOARD = "screen: Board, Waiting for start, this item: answer with the day"

# (try, run): each sends the owner to GitHub to answer.
_REFUSED = (
    ("Pick a quiet window and comment the chosen time on the issue.", _BOARD),
    ("Choose the standby machine, then comment its role on the issue", _BOARD),
    ("Read the proposals and reply in the PR with your choice", _BOARD),
    ("Run the benchmark and paste the table back into issue #273", _BOARD),
    ("Try the new export and leave a comment on the pull request", _BOARD),
    ("Try the new export and comment go on GitHub", _BOARD),
    ("Pick a quiet window for the machine move", f"browser: {_ISSUE}"),
    (f"Read the proposals at {_ISSUE} and decide each one", _BOARD),
    ("Pick a quiet window for the machine move", 'terminal: gh issue comment 7 --body "go"'),
)
# The step happens where it says, and the answer comes back on the Board.
_ACCEPTED = (
    ("Review the rendered pull request and answer on the Board",
     "browser: https://github.com/ferraroroberto/demo/pull/9/files"),
    ("Pick a quiet window; answer on the Board and the chief writes it on the issue", _BOARD),
    ("Add the deploy key to GitHub repository settings for the runner",
     "browser: https://github.com/ferraroroberto/demo/settings/keys"),
    ("Open the page and add a note on the issue card of the Board", _BOARD),
    ("Run the distill and check a comment on the issue names the file", _BOARD),
)


def check_board_answer(check: Callable[..., None], run: Callable[..., tuple], fake_gh: type,
                       issue: Callable[..., dict]) -> None:
    """Drive mark, finish, amend, repair and note with a fake `gh`."""

    def mark(try_text: str, run_line: str) -> tuple:
        fake = fake_gh(issue())
        code, out = run(["mark", "demo#7", "--kind", "before-start", "--reason", "the owner schedules it",
                         "--try", try_text, "--run", run_line, *_EXPECT], fake)
        return code, out, fake

    for try_text, run_line in _REFUSED:
        code, out, fake = mark(try_text, run_line)
        check(code == 2 and out.startswith("MARKED=refused") and "answer on the Board" in out and not fake.writes(),
              f"a GitHub-comment step is refused: {try_text!r} / {run_line!r} ({code}, {out})")
    for try_text, run_line in _ACCEPTED:
        code, out, _fake = mark(try_text, run_line)
        check(code == 0, f"a Board-answerable step is accepted: {try_text!r} / {run_line!r} ({code}, {out})")

    old = block.format_block(block.BEFORE_START, "why", "Choose a window and comment it on the issue", (),
                             "2026-11-01", run=[{"where": "browser", "text": _ISSUE}], expect="a comment")
    labelled = issue(labels=("needs-owner",), comments=(old,))
    fake = fake_gh(labelled)
    code, out = run(["amend", "demo#7", "--run", _BOARD, *_EXPECT], fake)
    check(code == 2 and "AMENDED=refused" in out and "--try" in out and not fake.writes(),
          f"amend cannot keep a try that sends him to GitHub ({code}, {out})")
    fake = fake_gh(labelled)
    code, out = run(["amend", "demo#7", "--try", "Choose a window and answer with it on the Board",
                     "--run", _BOARD, *_EXPECT], fake)
    check(code == 0, f"amend with a Board-answerable try lands ({code}, {out})")

    built = repair.build_try(block.BEFORE_START,
                             [("issue", "- [ ] Choose the standby machine and comment its role on the issue")])
    check(built is None, f"repair never quotes a GitHub-comment step into a note, got {built}")

    # note: one block, every label and the standing note kept.
    fake = fake_gh(labelled)
    code, out = run(["note", "demo#7", "--answer", "pending: next week,\nafter the backup"], fake)
    posted: Any = block.parse_block(fake.comments[0]) if fake.comments else {}
    edits: List[list] = [c for c in fake.writes() if c[:2] != ["issue", "comment"]]
    check(code == 0 and "NOTED=demo#7 kept=needs-owner" in out and len(fake.comments) == 1 and not edits,
          f"note posts one comment and touches no label ({code}, {out}, {edits})")
    check((posted.get("kind"), posted.get("answer")) == (block.NOTE, "pending: next week, after the backup"),
          f"note posts the answer as a one-line note block ({posted})")
    standing = block.open_block((old, fake.comments[0] if fake.comments else ""), block.BEFORE_START) or {}
    check(standing.get("try") == "Choose a window and comment it on the issue",
          f"the standing note survives the Board note ({standing})")

    for labels, answer, why in ((("bug",), "later", "no owner label"), (("needs-owner",), "  ", "an empty answer")):
        fake = fake_gh(issue(labels=labels))
        code, out = run(["note", "demo#7", "--answer", answer], fake)
        check(code == 2 and out.startswith("NOTED=refused") and not fake.writes(),
              f"note is refused with {why} ({code}, {out})")
    fake = fake_gh(labelled, fail=("issue comment",))
    code, out = run(["note", "demo#7", "--answer", "later"], fake)
    check(code == 3 and out.startswith("NOTED=unknown"), f"a note that did not land is unknown ({code}, {out})")
