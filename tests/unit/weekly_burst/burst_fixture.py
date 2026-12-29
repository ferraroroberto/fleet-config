"""Helpers the weekly-burst suites share: a seeded `gate` history, one in-process run, the newest summary.

Each suite sets `CLAUDE_HOOKS_STATE_DIR` to its own temp folder and puts `.claude/skills/weekly-burst` and
`skills/_lib` on `sys.path` before importing this module.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path

import burst
from unit_history import ledger


def seed_gate_history() -> None:
    """One green `gate` run in the ledger, so the medians leg has history to read."""
    rows = [{"kind": "unit", "run_id": "g1", "label": "gate", "unit": "steady", "status": "pass", "seconds": 2.0},
            {"kind": "run", "run_id": "g1", "label": "gate", "exit": 0, "seconds": 2.0, "spawns": 1, "units": 1}]
    path = ledger.ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def run_main(repo: Path, *args: str, env: dict | None = None) -> tuple[int, str]:
    """`burst.main(args)` against `repo` with `env` set for the run only: (exit code, what it printed)."""
    saved = burst.REPO
    burst.REPO = repo
    os.environ.update(env or {})
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            code = burst.main(list(args))
    finally:
        burst.REPO = saved
        for key in env or {}:
            os.environ.pop(key, None)
    return code, out.getvalue()


def latest_summary(state: Path) -> dict:
    """The newest run summary under `state`'s results folder."""
    newest = max((state / "weekly-burst").glob("*.json"))
    return json.loads(newest.read_text(encoding="utf-8"))
