"""A suite the fresh clone skips is not measured there (skills/_lib/unit_history/clone_baseline.py, fleet-config#2443).

A throwaway repo's fake gate reports the unit `routed` as skipped, with 3 spawns of routing overhead. Each case
drives the real refresh -> `gate_evidence run --units` -> ledger path: a suite skipped everywhere keeps its
entry and is named; an entry already below what the suite ran at here rises only with `--allow-additions`.

Run: `.venv/Scripts/python.exe tests/unit/test_value/test_clone_baseline_skipped.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path[:0] = [str(REPO / "tests" / "_lib"), str(REPO / "skills" / "_lib")]
from throwaway_dir import remove_dir  # noqa: E402

STATE = Path(tempfile.mkdtemp(prefix="clone_baseline_skip_state_"))
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(STATE)
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402
from git_run import run_git  # noqa: E402
from unit_history import clone_baseline as cb  # noqa: E402
from unit_history import ledger  # noqa: E402

_h = CheckHarness()
check = _h.check

FAKE_GATE = """import json, os
Path = __import__('pathlib').Path
Path(os.environ['FLEET_GATE_UNIT_REPORT']).write_text(
    json.dumps({'unit': 'routed', 'status': 'skip', 'seconds': 0.1}) + chr(10), encoding='utf-8')
Path(os.environ['FLEET_GATE_SPAWN_REPORT']).write_text(
    (json.dumps({'unit': 'routed'}) + chr(10)) * 3, encoding='utf-8')
"""
CONFIG = '[test_value_ratchet]\nenabled = true\nbase_ref = "main"\nunit_runner = ["tests/run_acceptance.py"]\n'


def commit_entry(repo: Path, entry: int) -> None:
    """A baseline holding `entry` for the routed suite, committed on main."""
    (repo / ".ratchets" / "test-value.json").write_text(
        json.dumps({"version": 1, "units": {"routed": entry}, "flake_count": 0, "flake_max_age_days": 14,
                    "hermetic": []}, indent=2) + "\n", encoding="utf-8")
    run_git(["-C", str(repo), "add", "-A"])
    run_git(["-C", str(repo), "commit", "-q", "-m", f"entry {entry}"])


def seed_primary(status: str, spawns: int) -> None:
    rows = [{"kind": "unit", "run_id": "r1", "label": "gate", "unit": "routed", "status": status, "spawns": spawns},
            {"kind": "run", "run_id": "r1", "label": "gate", "exit": 0}]
    ledger.ledger_path().parent.mkdir(parents=True, exist_ok=True)
    ledger.ledger_path().write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def refresh(repo: Path, allow_additions: bool) -> tuple[int, int, str]:
    """Exit code, the entry written and the output; the tree is restored for the next case."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cb.refresh(repo, allow_additions)
    path = repo / ".ratchets" / "test-value.json"
    entry = json.loads(path.read_text(encoding="utf-8"))["units"]["routed"]
    run_git(["-C", str(repo), "checkout", "--", "."])
    return code, entry, out.getvalue()


repo = init_repo()
try:
    (repo / "tests").mkdir()
    (repo / "tests" / "run_acceptance.py").write_text(FAKE_GATE, encoding="utf-8")
    (repo / ".fleet.toml").write_text(CONFIG, encoding="utf-8")
    (repo / ".ratchets").mkdir()

    commit_entry(repo, 295)
    seed_primary("skip", 3)
    code, entry, out = refresh(repo, False)
    check(code == 0 and entry == 295 and "routed: skipped, not measured" in out,
          f"a suite skipped everywhere keeps its entry and is named ({code}: {entry} {out})")

    commit_entry(repo, 3)
    seed_primary("pass", 298)
    code, entry, out = refresh(repo, False)
    check(code == 0 and entry == 3, f"without --allow-additions no entry rises ({code}: {entry} {out})")
    code, entry, out = refresh(repo, True)
    check(code == 0 and entry == 298 and "raised routed: 3 -> 298" in out,
          f"--allow-additions gives a skipped suite the count it ran at here ({code}: {entry} {out})")
finally:
    remove_dir(repo)
    remove_dir(STATE)

_h.report_and_exit("test_clone_baseline_skipped")
