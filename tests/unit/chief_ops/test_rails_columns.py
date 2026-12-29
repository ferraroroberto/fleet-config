"""chief rails: the Board's column sets are named once, and each reader scans the set its job needs.

Behaviour: a worker count and the repo-occupancy map read only the columns a session sits in, a
session lookup also reads `other`. Structure: `rails.py` spells a column name only in the two
constants, so a new reader cannot pick a third, unexplained set.

Run from the repo root: `.venv/Scripts/python.exe tests/unit/chief_ops/test_rails_columns.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import ast

from _suite import REPO, _h, _session_card, check, co  # noqa: E402

# isort: split
rails = co.rails

# ---- behaviour: which column set each reader scans -----------------------------
_SID_WORKER = "aaaa1111" + "0" * 24
_SID_OTHER = "bbbb2222" + "0" * 24
_worker = _session_card(session_id=_SID_WORKER, project="app-a", status="working")
# A card only `other` holds: alive, with a session id, as no real PR or job card is.
_other = _session_card(session_id=_SID_OTHER, project="app-b", status="working")
_cols = {"claude_turn": [_worker], "your_turn": [], "other": [_other]}

check(rails.WORKER_COLUMNS == ("claude_turn", "your_turn"), "the worker set is the two session columns")
check(rails.SESSION_COLUMNS == (*rails.WORKER_COLUMNS, "other"), "the lookup set is the worker set plus `other`")
check(rails.alive_worker_count(_cols) == 1, "the worker cap does not count a card in `other`")
check(set(rails.repo_occupancy(_cols)) == {"app-a"}, "repo occupancy does not read `other`")
check(rails.session_holds_live_pty(_cols, _SID_OTHER), "a lookup by session id reads `other`")
check(rails.find_session_status(_cols, _SID_OTHER) == "working", "a status lookup reads `other`")
check(rails.live_session_ids(_cols) == [_SID_WORKER, _SID_OTHER], "live ids run in column order, `other` last")
check(rails.resolve_session_id(_SID_OTHER[:8], _cols) == (_SID_OTHER, None), "a prefix resolves against `other` too")
check(rails.alive_worker_count({"claude_turn": None, "your_turn": None}) == 0, "a null column adds no cards")

# ---- structure: column names appear only in the two constants ------------------
_COLUMN_NAMES = {"claude_turn", "your_turn", "other"}
_tree = ast.parse((REPO / "skills" / "_lib" / "chief" / "rails.py").read_text(encoding="utf-8"))
_allowed = set()
for _node in _tree.body:
    if isinstance(_node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id in ("WORKER_COLUMNS", "SESSION_COLUMNS") for t in _node.targets):
        _allowed.update(id(n) for n in ast.walk(_node))
_docstrings = {id(n.value) for n in ast.walk(_tree) if isinstance(n, ast.Expr)}
_stray = sorted(
    {n.lineno for n in ast.walk(_tree)
     if isinstance(n, ast.Constant) and n.value in _COLUMN_NAMES
     and id(n) not in _allowed and id(n) not in _docstrings}
)
check(not _stray, f"rails.py spells a Board column name outside WORKER_COLUMNS/SESSION_COLUMNS (lines {_stray})")

_h.report_and_exit("test_rails_columns")
