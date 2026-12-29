"""Checks that `finish`, `clear` and `amend` act on the note of the right kind, run by `test_owner_check.py`.

An issue with both owner labels holds two notes; the newest comment says nothing
about which one a command is for.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Sequence, Tuple

from owner_check import block

_PR = "https://github.com/ferraroroberto/demo/pull/9"
_BOTH = ("needs-owner", "needs-validation")


def _note(kind: str, try_text: str, proof: Sequence[str] = ()) -> str:
    return block.format_block(kind, "why", try_text, proof, "2026-11-01")


def check_note_kind(check: Callable[..., None], run: Callable[..., tuple], fake_gh: type,
                    issue: Callable[..., dict], step_args: List[str]) -> None:
    """Drive finish, clear and amend over double-labelled issues on a fake repo that keeps its writes."""

    class Repo(fake_gh):
        """Issues by number as `(labels, comments)`; label edits and comments are there on the next read."""

        def __init__(self, issues: Dict[int, Tuple[Sequence[str], Sequence[str]]]) -> None:
            super().__init__(files="modified\tsrc/app.py\n")
            self.issues = {n: (list(labels), list(comments)) for n, (labels, comments) in issues.items()}

        def _data(self, number: int) -> dict:
            labels, comments = self.issues[number]
            return {**issue(labels=labels, comments=comments), "number": number}

        def __call__(self, args: Any) -> str:
            args = list(args)
            key = " ".join(args[:2])
            if key == "issue view":
                self.calls.append(args)
                return json.dumps(self._data(int(args[2])))
            if key == "issue list":
                self.calls.append(args)
                label = args[args.index("--label") + 1]
                return json.dumps([self._data(n) for n, (labels, _c) in self.issues.items() if label in labels])
            if key == "issue edit":
                labels = self.issues[int(args[2])][0]
                for flag, value in zip(args, args[1:]):
                    if flag == "--remove-label":
                        labels.remove(value)
            if key == "issue comment":
                self.issues[int(args[2])][1].append(Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8"))
            return super().__call__(args)

        def standing(self, number: int, kind: str) -> str:
            return str((block.open_block(self.issues[number][1], kind) or {}).get("try", ""))

    before = _note(block.BEFORE_START, "plug the spare drive in")
    after = _note(block.VALIDATE_AFTER, "open the export page", (_PR,))

    # finish: its own validate-after mark sits under a newer before-start note.
    fake = Repo({7: (_BOTH, (after, before))})
    code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "yes"], fake)
    check(code == 0 and "RETRACTED=yes label=needs-validation" in out and fake.issues[7][0] == ["needs-owner"],
          f"finish retracts its own mark under a newer before-start note ({code}, {out}, {fake.issues[7][0]})")
    check(fake.standing(7, block.BEFORE_START) == "plug the spare drive in"
          and not fake.standing(7, block.VALIDATE_AFTER),
          f"the retraction ends the validate-after note only ({fake.issues[7][1][-1]})")

    # clear: each label's siblings are matched against that label's own note.
    other = _note(block.VALIDATE_AFTER, "check the totals column")
    fake = Repo({
        7: (_BOTH, (before, after)),
        8: (("needs-owner",), (before,)),
        9: (("needs-validation",), (after,)),
        10: (_BOTH, (other, before)),
        11: (("needs-owner",), (_note(block.BEFORE_START, "open the export page"),)),
        12: (_BOTH, (before, after)),
    })
    code, out = run(["clear", "demo#7", "--answer", "done"], fake)
    left = {n: sorted(labels) for n, (labels, _c) in fake.issues.items()}
    check(code == 0 and left == {7: [], 8: [], 9: [], 10: ["needs-validation"], 11: ["needs-owner"], 12: []},
          f"clear takes the same-step siblings of each kind and no other ({code}, {out}, {left})")
    check(fake.standing(10, block.VALIDATE_AFTER) == "check the totals column",
          "a sibling cleared for one kind keeps its other note")

    # clear: a newer note of a kind the issue is no longer labelled for is not the answered one.
    fake = Repo({7: (("needs-owner",), (before, after)), 8: (("needs-owner",), (before,)),
                 9: (("needs-validation",), (after,))})
    code, out = run(["clear", "demo#7", "--answer", "done"], fake)
    check(code == 0 and fake.issues[8][0] == [] and fake.issues[9][0] == ["needs-validation"],
          f"clear matches siblings of the labelled kind, not of the newest note ({code}, {out})")

    # amend: two labels need --kind, one label does not.
    fake = Repo({7: (_BOTH, (before, after))})
    code, out = run(["amend", "demo#7", *step_args], fake)
    check(code == 2 and out.startswith("AMENDED=refused") and "--kind" in out and not fake.writes(),
          f"amend on a double-labelled issue without --kind is refused ({code}, {out})")
    for kind, try_text in ((block.BEFORE_START, "plug the spare drive in"),
                           (block.VALIDATE_AFTER, "open the export page")):
        fake = Repo({7: (_BOTH, (before, after))})
        code, out = run(["amend", "demo#7", "--kind", kind, *step_args], fake)
        posted = block.parse_block(fake.comments[0]) if fake.comments else {}
        check(code == 0 and (posted.get("kind"), posted.get("try")) == (kind, try_text),
              f"amend --kind {kind} edits that note ({code}, {out}, {posted})")
    fake = Repo({7: (("needs-owner",), (before, after))})
    code, out = run(["amend", "demo#7", *step_args], fake)
    posted = block.parse_block(fake.comments[0]) if fake.comments else {}
    check(code == 0 and posted.get("kind") == block.BEFORE_START,
          f"one label: amend needs no --kind and takes that label's note ({code}, {out})")
    fake = Repo({7: (("needs-owner",), (before, after))})
    code, out = run(["amend", "demo#7", "--kind", block.VALIDATE_AFTER, *step_args], fake)
    check(code == 2 and "AMENDED=refused" in out and not fake.writes(),
          f"--kind of a label the issue does not carry is refused ({code}, {out})")
