"""Tests for the fresh-clone spawn baselines (skills/_lib/unit_history/clone_baseline.py, fleet-config#2323).

A throwaway repo holds a fake gate whose unit `tree_bound` spawns 11 times where a gitignored marker file
exists (the working tree) and 13 times where it does not (a fresh clone), the shape of the drift that
turned the weekly burst red. A suite the fresh clone skips is not measured there: skipped everywhere it keeps
its entry and is named, and an entry below what it ran at here rises only with `--allow-additions`. Each
case drives the real refresh -> `gate_evidence run --units` -> ledger path:

  refresh   a clone count above the unit's entry exits 1, names both counts and leaves the baseline as it
            was; an entry with room becomes the larger of the clone count and the checkout's high, never
            above the old entry, so a suite the last runs routed out keeps its ceiling; a unit the clone
            no longer runs is dropped; a dirty tree is exit 2;
  gate      a clone count above the entry and the checkout's range fails and names both counts; counts that
            match, a clone count below the primary one, one inside the checkout's run-to-run range and the
            host unit's pass; with no clone record a changed baseline fails and an unchanged one
            passes as not compared; no merge base is not confirmed (None), never a pass.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/test_value/test_clone_refresh.py`  (also invoked by tests/run_acceptance.py)
"""
# test-value-exempt: the two clone-baseline suites merged into one; every case in it ran before

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path[:0] = [str(REPO / "tests" / "_lib"), str(REPO / "skills" / "_lib")]
from throwaway_dir import remove_dir  # noqa: E402

STATE = Path(tempfile.mkdtemp(prefix="clone_baseline_state_"))
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(STATE)
import gate_evidence  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402
from git_run import run_git  # noqa: E402
from unit_history import clone_baseline as cb  # noqa: E402
from unit_history import ledger  # noqa: E402

_h = CheckHarness()
check = _h.check

# Reports units and spawns the way the gate's reporters do; the spawn count depends on the tree.
FAKE_GATE = """import json, os
from pathlib import Path
root = Path(__file__).resolve().parent.parent
bound = 11 if (root / 'IGNORED_MARKER').exists() else 13
units = [{'unit': 'tree_bound', 'status': 'pass', 'seconds': 0.1}, {'unit': 'steady', 'status': 'pass', 'seconds': 0.1}]
Path(os.environ['FLEET_GATE_UNIT_REPORT']).write_text(''.join(json.dumps(u) + chr(10) for u in units), encoding='utf-8')
spawns = ['tree_bound'] * bound + ['steady'] * 2
Path(os.environ['FLEET_GATE_SPAWN_REPORT']).write_text(''.join(json.dumps({'unit': u}) + chr(10) for u in spawns),
                                                       encoding='utf-8')
"""
CONFIG = '[test_value_ratchet]\nenabled = true\nbase_ref = "main"\nunit_runner = ["tests/run_acceptance.py"]\n'
BASELINE = Path(".ratchets") / "test-value.json"
PRIMARY = {"tree_bound": 11, "steady": 2}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def set_baseline(repo: Path, units: dict) -> None:
    (repo / BASELINE).write_text(json.dumps({"version": 1, "units": units, "flake_count": 0,
                                             "flake_max_age_days": 14, "hermetic": []}, indent=2) + "\n",
                                 encoding="utf-8")


def baseline_units(repo: Path) -> dict:
    return json.loads((repo / BASELINE).read_text(encoding="utf-8"))["units"]


def commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def seed_primary_gate(tree: str) -> None:
    """One primary `gate` run in the ledger, as the working tree's own gate would have written it."""
    rows = [{"kind": "unit", "run_id": "p1", "label": "gate", "wtree": tree, "unit": u, "status": "pass",
             "seconds": 0.1, "spawns": n} for u, n in PRIMARY.items()]
    rows.append({"kind": "run", "run_id": "p1", "label": "gate", "wtree": tree, "exit": 0, "seconds": 0.2,
                 "spawns": sum(PRIMARY.values()), "units": len(PRIMARY)})
    path = ledger.ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def refresh(repo: Path, *flags: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cb.refresh(repo, "--allow-additions" in flags)
    return code, out.getvalue()


def make_repo(gate: str = FAKE_GATE) -> Path:
    repo = init_repo()
    (repo / "tests").mkdir()
    (repo / "tests" / "run_acceptance.py").write_text(gate, encoding="utf-8")
    (repo / ".gitignore").write_text("IGNORED_MARKER\n", encoding="utf-8")
    (repo / "IGNORED_MARKER").write_text("only the working tree has this\n", encoding="utf-8")
    (repo / ".fleet.toml").write_text(CONFIG, encoding="utf-8")
    (repo / ".ratchets").mkdir()
    set_baseline(repo, dict(PRIMARY))
    commit(repo, "fake gate")
    return repo


repo = make_repo()
try:
    tree, _ = gate_evidence.tree_hash(repo)
    seed_primary_gate(tree)

    # ---- refresh: a clone count above the entry fails by name and leaves the baseline alone ----
    code, out = refresh(repo)
    check(code == 1 and "tree_bound: 13 spawns in a fresh clone, at most 11 in this checkout, baseline 11" in out,
          f"refresh: a clone count over its entry exits 1 naming both counts ({code}: {out})")
    check(baseline_units(repo) == PRIMARY, f"refresh: a failing refresh leaves the baseline as it was ({baseline_units(repo)})")
    clone_rows = [r for r in ledger.load(label=cb.CLONE_LABEL) if r.get("kind") == "unit"]
    check({r["unit"]: r["spawns"] for r in clone_rows} == {"tree_bound": 13, "steady": 2},
          f"refresh: the clone's gate ran without the ignored file and landed in the ledger ({clone_rows})")

    # ---- gate: the same tree now fails, naming the clone count and this tree's count ----
    ok, lines = cb.gate_verdict(repo, tree, PRIMARY)
    check(ok is False and any("13 spawns in a fresh clone, at most 11 in this checkout" in line for line in lines),
          f"gate: a count that is higher in a fresh clone than its entry fails with both counts ({ok}: {lines})")

    # ---- gate: matching counts, or a lower clone count, pass ----
    records = STATE / "fake-records.json"
    cb.save_record("same", None, PRIMARY, records)
    ok, lines = cb.gate_verdict(repo, "same", PRIMARY, records)
    check(ok is True, f"gate: counts that match in both trees pass ({ok}: {lines})")
    cb.save_record("lower", None, {"tree_bound": 0, "steady": 2}, records)
    ok, lines = cb.gate_verdict(repo, "lower", PRIMARY, records)
    check(ok is True, f"gate: a clone count below the primary one passes ({ok}: {lines})")
    noisy = [{"kind": "run", "run_id": "n1", "label": "gate"},
             {"kind": "unit", "run_id": "n1", "label": "gate", "unit": "tree_bound", "spawns": 13}]
    ok, lines = cb.gate_verdict(repo, tree, PRIMARY, history=noisy)
    check(ok is True, f"gate: a clone count the checkout has also reached is noise, not the tree ({ok}: {lines})")
    check(cb.tree_dependent({"host": 9}, {"host": 3}, {"host": 3}, skip="host") == [],
          "gate: the unit that runs the verdict is left out, as the flake rule leaves it out")

    # ---- gate without a record: an unchanged baseline is not compared, a changed one fails ----
    ok, lines = cb.gate_verdict(repo, "unmeasured", PRIMARY, records)
    check(ok is True and "not compared" in " ".join(lines), f"gate: no record and no baseline change passes as not compared ({lines})")
    git(repo, "checkout", "-q", "-b", "feat")
    set_baseline(repo, {**PRIMARY, "new_unit": 1})
    commit(repo, "a baseline taken in the primary checkout")
    ok, lines = cb.gate_verdict(repo, "unmeasured", PRIMARY, records)
    check(ok is False and "no fresh-clone refresh wrote it" in " ".join(lines),
          f"gate: a baseline change no fresh clone measured fails and names the refresh ({ok}: {lines})")
    (repo / ".fleet.toml").write_text(CONFIG.replace('"main"', '"no-such-ref"'), encoding="utf-8")
    ok, lines = cb.gate_verdict(repo, "unmeasured", PRIMARY, records)
    check(ok is None, f"gate: no merge base is not confirmed, never a pass ({ok}: {lines})")
    git(repo, "checkout", "--", ".fleet.toml")

    # ---- refresh: a dirty tree is refused ----
    (repo / "untracked.txt").write_text("x\n", encoding="utf-8")
    code, out = refresh(repo)
    check(code == 2 and "commit first" in out, f"refresh: a dirty tree exits 2 ({code}: {out})")
    (repo / "untracked.txt").unlink()

    # ---- refresh: with room, the entry becomes the larger count and the next gate on that tree passes ----
    set_baseline(repo, {"tree_bound": 20, "steady": 5, "gone": 4})
    commit(repo, "a baseline with room")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--ff-only", "feat")
    git(repo, "checkout", "-q", "feat")
    set_baseline(repo, {"tree_bound": 20, "steady": 1, "gone": 4})
    commit(repo, "an earlier refresh in this diff saw a lower count for a unit the diff then grew")
    code, out = refresh(repo)
    got = baseline_units(repo)
    check(code == 0 and got == {"tree_bound": 13, "steady": 2} and "steady" not in out,
          f"refresh: each entry becomes the larger of the clone count and the checkout's high, shrink-only, "
          f"and a unit the clone no longer runs is dropped; shrink-only holds against the merge base, not an "
          f"earlier refresh in the same diff ({code}: {got} {out})")
    units, _ = cb.new_entries({"routed": 298}, {"routed": 3}, {"routed": 298}, False)
    check(units == {"routed": 298}, f"refresh: a suite the clone routed out keeps the ceiling the checkout reached ({units})")
    units, notes = cb.new_entries({}, {"fresh": 4}, {"fresh": 6}, True)
    check(units == {"fresh": 6} and notes, f"refresh: --allow-additions records a new unit at its higher count ({units})")
    units, _ = cb.new_entries({}, {"fresh": 4}, {}, False)
    check(units == {}, f"refresh: without --allow-additions a new unit is not recorded ({units})")
    after, _ = gate_evidence.tree_hash(repo)
    ok, lines = cb.gate_verdict(repo, after, PRIMARY)
    check(ok is True, f"gate: the tree a refresh wrote is measured, and its counts pass ({ok}: {lines})")
    (repo / "later.txt").write_text("a fix after the refresh\n", encoding="utf-8")
    commit(repo, "baseline plus a later fix")
    later, _ = gate_evidence.tree_hash(repo)
    ok, lines = cb.gate_verdict(repo, later, PRIMARY)
    check(ok is True and "the refresh that wrote this baseline" in " ".join(lines),
          f"gate: a later edit keeps the refresh's record, found by the entries it wrote ({ok}: {lines})")
    set_baseline(repo, {"tree_bound": 13, "steady": 1})
    commit(repo, "a hand-edited entry")
    edited, _ = gate_evidence.tree_hash(repo)
    ok, lines = cb.gate_verdict(repo, edited, PRIMARY)
    check(ok is False and "no fresh-clone refresh wrote it" in " ".join(lines),
          f"gate: a hand-edited baseline no refresh wrote fails ({ok}: {lines})")
finally:
    remove_dir(repo)


# A gate that reports the unit `routed` as skipped, with 3 spawns of routing overhead.
SKIPPED_GATE = """import json, os
Path = __import__('pathlib').Path
Path(os.environ['FLEET_GATE_UNIT_REPORT']).write_text(
    json.dumps({'unit': 'routed', 'status': 'skip', 'seconds': 0.1}) + chr(10), encoding='utf-8')
Path(os.environ['FLEET_GATE_SPAWN_REPORT']).write_text(
    (json.dumps({'unit': 'routed'}) + chr(10)) * 3, encoding='utf-8')
"""


def skipped_case(repo: Path, entry: int, status: str, spawns: int, *flags: str) -> tuple[int, int, str]:
    """`entry` committed for the routed suite and one primary run of it in the ledger: the refresh's
    exit code, the entry it wrote and its output. The tree is restored for the next case."""
    set_baseline(repo, {"routed": entry})
    run_git(["-C", str(repo), "add", "-A"])
    run_git(["-C", str(repo), "commit", "-q", "--allow-empty", "-m", f"entry {entry}"])
    rows = [{"kind": "unit", "run_id": "r1", "label": "gate", "unit": "routed", "status": status, "spawns": spawns},
            {"kind": "run", "run_id": "r1", "label": "gate", "exit": 0}]
    ledger.ledger_path().write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    code, out = refresh(repo, *flags)
    written = baseline_units(repo)["routed"]
    run_git(["-C", str(repo), "checkout", "--", "."])
    return code, written, out


repo = make_repo(SKIPPED_GATE)
try:
    code, entry, out = skipped_case(repo, 295, "skip", 3)
    check(code == 0 and entry == 295 and "routed: skipped, not measured" in out,
          f"a suite skipped everywhere keeps its entry and is named ({code}: {entry} {out})")
    code, entry, out = skipped_case(repo, 3, "pass", 298)
    check(code == 0 and entry == 3, f"without --allow-additions no entry rises ({code}: {entry} {out})")
    code, entry, out = skipped_case(repo, 3, "pass", 298, "--allow-additions")
    check(code == 0 and entry == 298 and "raised routed: 3 -> 298" in out,
          f"--allow-additions gives a skipped suite the count it ran at here ({code}: {entry} {out})")
finally:
    remove_dir(repo)
    remove_dir(STATE)

_h.report_and_exit("test_clone_refresh")
