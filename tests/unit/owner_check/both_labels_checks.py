"""Checks for an issue carrying both owner labels, run by `test_owner_check.py`.

An issue holds a before-start and a validate-after note at once, so each reader
must find its own kind's note under a newer one of the other kind.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from owner_check import block


def check_both_labels(check: Callable[..., None], run: Callable[..., tuple], fake_gh: type,
                      issue: Callable[..., dict]) -> None:
    """Drive list, repair and gate over one double-labelled issue on the suite's fake `gh`."""

    class BothLabels(fake_gh):
        """Issue 7 carries both labels, and a posted comment is there on the next read."""

        def __init__(self, *bodies: str) -> None:
            super().__init__()
            self.bodies = list(bodies)

        def __call__(self, args: Any) -> str:
            args = list(args)
            key = " ".join(args[:2])
            if key in ("issue list", "issue view"):
                self.calls.append(args)
                data = issue(labels=tuple(block.LABELS.values()), body="- [ ] on the tower, plug in the spare drive",
                             comments=self.bodies)
                return json.dumps([data] if key == "issue list" else data)
            out = super().__call__(args)
            if key == "issue comment":
                self.bodies.append(self.comments[-1])
            return out

    notes = [block.format_block(kind, "why", f"the {kind} step on the tower", (), "2026-11-01")
             for kind in (block.BEFORE_START, block.VALIDATE_AFTER)]
    fake = BothLabels(*notes)
    outs = [run(argv, fake) for argv in (["list", "--repo", "demo"], ["list", "--repo", "demo"],
                                         ["repair", "--repo", "demo", "--apply"])]
    check(not fake.comments and all(code == 0 for code, _ in outs) and "note=missing" not in outs[1][1],
          f"both labels, a note of each kind: list and repair post nothing ({len(fake.comments)} posted, {outs})")
    code, out = run(["gate", "demo#7"], fake)
    check(code == 1 and "TRY=the before-start step on the tower" in out,
          f"gate reads the before-start note under a newer validate-after one ({code}, {out})")

    fake = BothLabels()
    for _ in range(3):
        run(["list", "--repo", "demo"], fake)
    check(sorted(block.parse_block(c)["kind"] for c in fake.comments) == sorted(block.LABELS),
          f"both labels, no note: one note per kind, once ({len(fake.comments)} posted)")

    fake = BothLabels(*notes, block.format_block(block.CLEARED, "answered", "", (), "2026-11-02", answer="ok"))
    code, out = run(["list", "--repo", "demo", "--no-repair"], fake)
    check(out.count("note=missing") == 2, f"a note before a cleared block no longer counts ({out})")
