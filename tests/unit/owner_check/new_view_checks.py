"""Checks that `finish` asks for visual proof only where `ui_proof` can give one, run by `test_owner_check.py`.

Each case points the checkout lookup at a throwaway folder holding a real
`## UX surface` block, and asks `ui_proof` the same question to pin that the two
tools agree. No git process runs: the lookup itself is `ui_proof`'s, tested with it.
"""

from __future__ import annotations

import contextlib
import tempfile
from pathlib import Path
from typing import Callable, Iterator, Optional

from ui_proof import merge_gate, proof

_VIEW = "webapp/static/views/new.html"
# A view module outside every UX path the fixture declares or `ux_surface` defaults to.
_OFF_SURFACE = "src/views/card.js"
_GATED = "## UX surface\n- design spec applies: yes\n- paths:\n  - webapp/static/**\n"
_UNGATED = "## UX surface\n- design spec applies: no\n"


@contextlib.contextmanager
def _checkout(claude_md: Optional[str]) -> Iterator[Path]:
    """The checkout the lookup finds: a folder holding `claude_md`, or none at all for None."""
    original = merge_gate.resolve_checkout
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        if claude_md is not None:
            (repo / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
        found = (repo, "owner/demo", "") if claude_md is not None else (None, None, "no local checkout")
        merge_gate.resolve_checkout = lambda cwd, slug: found
        try:
            yield repo
        finally:
            merge_gate.resolve_checkout = original


def check_new_view(check: Callable[..., None], run: Callable[..., tuple], fake_gh: type,
                   issue: Callable[..., dict]) -> None:
    """Drive finish over an enhancement that adds a view, on gated, ungated and absent checkouts."""

    def finish(path: str, pr_body: str = "") -> tuple:
        fake = fake_gh(issue(labels=("enhancement",)), f"added\t{path}\n")
        fake.pr_body = pr_body
        code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "yes", "--try", "open it"], fake)
        return code, out, fake.writes()

    with _checkout(_UNGATED) as repo:
        state = proof.evaluate(repo, changed=[_VIEW]).state
        code, out, writes = finish(_VIEW)
        check(state == "n/a" and code == 0 and "OWNER_CHECK=none" in out and "VISUAL_PROOF=n/a" in out and not writes,
              f"no design-gated surface: ui_proof says n/a, so a new view is not refused ({state}, {code}, {out})")

    with _checkout(_GATED):
        code, out, writes = finish(_VIEW, "VISUAL_PROOF=n/a")
        check(code == 2 and "OWNER_CHECK=refused" in out and "VISUAL_PROOF=fresh" in out and not writes,
              f"a design-gated view is refused whatever n/a the PR body claims ({code}, {out})")
        code, out, writes = finish(_VIEW, "Test plan\nVISUAL_PROOF=fresh")
        check(code == 0 and "OWNER_CHECK=none" in out, f"the same view with VISUAL_PROOF=fresh is none ({code}, {out})")

    with _checkout(_GATED) as repo:
        state = proof.evaluate(repo, changed=[_OFF_SURFACE]).state
        code, out, writes = finish(_OFF_SURFACE)
        check(state == "n/a" and code == 0 and "OWNER_CHECK=none" in out,
              f"a diff off the UX surface is n/a to ui_proof, so no fresh line is asked for ({state}, {code}, {out})")

    with _checkout(None):
        code, out, writes = finish(_VIEW)
        check(code == 3 and "OWNER_CHECK=unknown" in out and not writes,
              f"no local checkout to read the surface from is unknown, never a pass ({code}, {out})")
