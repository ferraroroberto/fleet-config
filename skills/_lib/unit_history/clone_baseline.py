"""Spawn-budget baselines measured in a fresh clone, and the gate's check against them.

    python skills/_lib/unit_history/clone_baseline.py refresh [--allow-additions]

A unit's spawn count can depend on the tree it runs in: a gitignored file, the checkout folder name or a
`.venv` only the primary checkout has. A baseline taken in the primary checkout then passes the lane that
set it and fails the weekly burst's fresh-clone gate days later. So the baseline is refreshed here, the
same way the burst's hermetic leg builds its tree:

  refresh  A detached fresh clone of HEAD runs the full gate through `gate_evidence run --units` (label
           `baseline-clone`). Each unit's entry becomes the larger of its fresh-clone count and its high
           over this checkout's last `PRIMARY_WINDOW` gate runs, and still only shrinks. A unit the clone
           skipped is not measured there: it keeps its entry unless a run here measured it, and only
           `--allow-additions` raises it to that count. A tree-dependent unit fails the refresh by name,
           both counts shown, and the baseline is left as it was. The clone counts are recorded in the hooks state dir
           against the tree hash the working tree has afterwards and against the entries it wrote.

  gate     `gate_verdict` (the acceptance unit `_clone_spawn_parity_check`) reads the run's live spawns. A
           fresh-clone record for this tree exists: a tree-dependent unit fails, naming the clone count and
           this checkout's count, because the weekly fresh-clone gate would fail it. No record for this tree:
           a spawn baseline changed in this diff is judged by the record of the refresh that wrote it, and
           fails when no refresh did; an unchanged baseline passes and says nothing was compared.

Tree-dependent means the clone count is above the unit's entry and above every count the unit reached
in this checkout's last `PRIMARY_WINDOW` gate runs (and this run): a clone count inside that range is
run-to-run noise the primary gate shares, not a property of the tree. The unit that runs the verdict
(`host_unit`) is left out, as the vendored flake rule leaves it out: its count grows with the new units
it judges. A clone count below the primary count is not a failure either: units that skip work a clone cannot do (sibling
repos, a `.venv`) legitimately spawn less there, and the primary gate already holds them to their entry.
The ratchet script and the burst engine are vendored and stay untouched; this file is this repo's own.

Exit codes for `refresh`: 0 written, 1 a tree-dependent unit, 2 a dirty tree or bad
arguments, 3 a fact could not be established (no clone, no ledger row for the clone run).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Collection, Dict, List, Mapping, Optional, Sequence, Tuple

LIB = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LIB))
import gate_evidence  # noqa: E402
from fleet_core import fleet_toml, hooks_state, runtime_files  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from git_run import run_git  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402

from unit_history import ledger, weekly_burst  # noqa: E402

REPO = LIB.parent.parent
CLONE_LABEL = "baseline-clone"
RECORDS_NAME = "test-value-clone-spawns.json"
# One record per refresh; a few weeks of refreshes across lanes is plenty to find the current tree's.
KEEP_RECORDS = 16
GIT_TIMEOUT_S = 60
GATE = ("tests/run_acceptance.py",)
# About a week of gate runs across lanes: enough to see a unit's normal spread, recent enough to follow a fix.
PRIMARY_WINDOW = 50

Counts = Dict[str, int]


def records_path() -> Path:
    return hooks_state.state_dir() / RECORDS_NAME


def load_records(path: Optional[Path] = None) -> List[dict]:
    """The recorded fresh-clone counts, oldest first; an unreadable file is no record."""
    try:
        data = json.loads((path or records_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("records") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("spawns"), dict)] if isinstance(rows, list) else []


def units_sha(units: Mapping[str, int]) -> str:
    """A content hash of a baseline's unit entries, so a refresh's output is recognised on any later tree."""
    return hashlib.sha256(json.dumps(dict(sorted(units.items()))).encode("utf-8")).hexdigest()


def clone_counts_for(tree: Optional[str], path: Optional[Path] = None,
                     units: Optional[Mapping[str, int]] = None) -> Optional[Counts]:
    """The newest fresh-clone counts recorded for `tree` or, given `units`, by the refresh that wrote them.

    None when no refresh measured either."""
    sha = units_sha(units) if units is not None else None
    for row in reversed(load_records(path)):
        if (tree and tree in (row.get("tree"), row.get("clone_tree"))) or (sha and row.get("units_sha") == sha):
            return {str(u): int(n) for u, n in row["spawns"].items()}
    return None


def save_record(tree: str, clone_tree: Optional[str], spawns: Mapping[str, int], path: Optional[Path] = None,
                units: Optional[Mapping[str, int]] = None) -> None:
    """Record a refresh's clone counts; `units` are the entries it wrote, absent when it wrote none."""
    target = runtime_files.checked(path or records_path())
    rows = load_records(target)[-(KEEP_RECORDS - 1):]
    rows.append({"utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tree": tree,
                 "clone_tree": clone_tree, "spawns": dict(sorted(spawns.items())),
                 "units_sha": units_sha(units) if units is not None else None})
    runtime_files.make_dirs(target.parent, parents=True, exist_ok=True)
    hooks_state.atomic_write_text(target, json.dumps({"records": rows}, indent=1) + "\n")


def primary_high(rows: Sequence[dict], label: str = "gate", window: int = PRIMARY_WINDOW) -> Counts:
    """Per unit the highest spawn count over the last `window` runs of `label` in this checkout's ledger.

    A skipped unit did not run, so its row is no count."""
    runs = set([r["run_id"] for r in rows if r.get("kind") == "run" and r.get("label") == label][-window:])
    high: Counts = {}
    for r in rows:
        if r.get("kind") == "unit" and r.get("run_id") in runs and r.get("status") != "skip":
            unit = str(r["unit"])
            high[unit] = max(high.get(unit, 0), int(r.get("spawns") or 0))
    return high


def tree_dependent(clone: Mapping[str, int], primary: Mapping[str, int], entries: Mapping[str, int],
                   skip: str = "") -> List[str]:
    """One line per unit whose clone count is above both its entry and its primary range, naming both counts."""
    lines = []
    for unit in sorted(clone):
        entry, top = entries.get(unit), primary.get(unit)
        if unit == skip or entry is None or clone[unit] <= entry or (top is not None and clone[unit] <= top):
            continue
        seen = f"at most {top} in this checkout" if top is not None else "not run in this checkout"
        lines.append(f"{unit}: {clone[unit]} spawns in a fresh clone, {seen}, baseline {entry}: the weekly "
                     f"fresh-clone gate would fail it; make its count independent of the tree")
    return lines


def new_entries(old: Mapping[str, int], clone: Mapping[str, int], high: Mapping[str, int],
                allow_additions: bool, skipped: Collection[str] = ()) -> Tuple[Counts, List[str]]:
    """Each unit the clone ran gets `min(old, max(clone, primary high))`: shrink-only, never below either tree.

    The primary high spans `PRIMARY_WINDOW` runs, not the vendored three, so a suite the last few runs routed
    out, or a count at the low end of its noise, keeps the ceiling it really reaches. A unit the clone's full
    gate no longer runs is dropped; a new one is added only with `allow_additions`. `old` is the baseline at
    the merge base, so the entries only shrink against the default branch, and a unit this diff adds is
    measured again on every refresh rather than held to what an earlier refresh in the same diff saw.

    A unit in `skipped` did not run in the clone, so only a run here measures it: with none it keeps its
    entry, and `allow_additions` also raises an entry below that count, since nothing else could."""
    units: Counts = {}
    notes: List[str] = []
    for unit in sorted(clone):
        reach = max(clone[unit], high.get(unit, 0))
        if unit in old and unit in skipped:
            ran = high.get(unit)
            if ran is None:
                units[unit] = old[unit]
                notes.append(f"{unit}: skipped, not measured, entry {old[unit]} kept")
            elif allow_additions and ran > old[unit]:
                units[unit] = ran
                notes.append(f"raised {unit}: {old[unit]} -> {ran} (skipped in the clone, measured here)")
            else:
                units[unit] = min(old[unit], ran)
        elif unit in old:
            units[unit] = min(old[unit], reach)
        elif allow_additions:
            units[unit] = reach
            notes.append(f"added {unit}: {reach} spawns")
    notes.extend(f"dropped {unit}: not in the fresh clone's gate" for unit in sorted(set(old) - set(clone)))
    return units, notes


def load_ratchet() -> ModuleType:
    """The vendored test-value ratchet, loaded by path: its capture rules stay the single source."""
    path = REPO / "scripts" / "test_value_ratchet.py"
    spec = importlib.util.spec_from_file_location("test_value_ratchet", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is missing")
    module = sys.modules[spec.name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _settings(repo: Path) -> dict:
    """The repo's `[test_value_ratchet]` table; empty when `.fleet.toml` lacks it."""
    return fleet_toml.table(fleet_toml.load(repo), "test_value_ratchet") or {}


def _baseline_file(repo: Path) -> Path:
    return repo / str(_settings(repo).get("baseline", ".ratchets/test-value.json"))


def _units_of(text: Optional[str]) -> Optional[Counts]:
    try:
        units = json.loads(text or "").get("units")
    except (ValueError, AttributeError):
        return None
    return {str(u): int(n) for u, n in units.items()} if isinstance(units, dict) else None


def base_units(repo: Path) -> Tuple[Optional[Counts], str]:
    """`(units, "")` of the spawn baseline at the merge base with `base_ref`, or `(None, reason)`."""
    table = _settings(repo)
    base_ref = str(table.get("base_ref", "origin/main"))
    rel = str(table.get("baseline", ".ratchets/test-value.json"))
    base = run_git(["-C", str(repo), "merge-base", "HEAD", base_ref], timeout=GIT_TIMEOUT_S)
    if base.returncode != 0 or not base.stdout.strip():
        return None, f"no merge base with {base_ref}"
    shown = run_git(["-C", str(repo), "show", f"{base.stdout.strip()}:{rel}"], timeout=GIT_TIMEOUT_S)
    if shown.returncode != 0:
        return {}, ""  # the baseline is new in this diff
    units = _units_of(shown.stdout)
    return (units, "") if units is not None else (None, f"the merge base's {rel} does not parse")


def gate_verdict(repo: Path, tree: Optional[str], here: Mapping[str, int], records: Optional[Path] = None,
                 history: Optional[Sequence[dict]] = None) -> Tuple[Optional[bool], List[str]]:
    """`(ok, lines)` for this run: True passes, False fails, None could not be established.

    `here` is this run's per-unit spawns; `history` the ledger rows (default: this machine's ledger)."""
    path = _baseline_file(repo)
    entries = _units_of(path.read_text(encoding="utf-8")) if path.exists() else None
    if entries is None:
        return None, ["the spawn baseline is missing or does not parse"]
    clone, source = clone_counts_for(tree, records), "this tree"
    if clone is None:
        before, reason = base_units(repo)
        if before is None:
            return None, [reason]
        if before == entries:
            return True, ["no fresh-clone count for this tree and the spawn baseline is unchanged: not compared"]
        # A changed baseline must be a refresh's output; later edits elsewhere in the tree keep its record.
        clone, source = clone_counts_for(None, records, entries), "the refresh that wrote this baseline"
        if clone is None:
            return False, ["the spawn baseline changed in this diff but no fresh-clone refresh wrote it: run "
                           "`skills/_lib/unit_history/clone_baseline.py refresh` (add --allow-additions for a new "
                           "unit) from a committed tree, then commit what it writes"]
    settings = _settings(repo)
    high = primary_high(ledger.load() if history is None else history, str(settings.get("label", "gate")))
    for unit, count in here.items():
        high[unit] = max(high.get(unit, 0), count)
    lines = tree_dependent(clone, high, entries, str(settings.get("host_unit", "")))
    return (False, lines) if lines else (True, [f"{len(clone)} units' fresh-clone counts, from {source}, are "
                                                f"within their baselines"])


def _newest_run(rows: Sequence[dict], seen: set) -> Optional[str]:
    """The newest run id in `rows` that is not in `seen`."""
    fresh = [r["run_id"] for r in rows if r.get("kind") == "run" and r["run_id"] not in seen]
    return fresh[-1] if fresh else None


def _gate_in(clone: Path, gate: Sequence[str]) -> int:
    """The gate in `clone` through the evidence helper, so its units and spawns land in the ledger."""
    argv = [sys.executable, str(LIB / "gate_evidence.py"), "run", "--label", CLONE_LABEL, "--units",
            "--repo", str(clone), "--", *weekly_burst.command(clone, list(gate))]
    print(f"▶ refresh: the gate in a fresh clone of HEAD ({' '.join(gate)})", flush=True)
    # subprocess-timeout-exempt: a full gate run in the foreground; its length is the caller's to bound
    return subprocess.run(argv, cwd=str(clone), creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                          check=False).returncode


def refresh(repo: Path, allow_additions: bool, gate: Sequence[str] = GATE,
            records: Optional[Path] = None) -> int:
    status = run_git(["-C", str(repo), "status", "--porcelain"], timeout=GIT_TIMEOUT_S)
    if status.returncode != 0 or status.stdout.strip():
        print("refresh: commit first -- the fresh clone sees HEAD only, so a dirty tree would be measured wrong")
        return 2
    tvr = load_ratchet()
    cfg = tvr.load_config(repo)
    if cfg is None:
        print("refresh: the test-value ratchet is not enabled in .fleet.toml")
        return 2
    path = _baseline_file(repo)
    baseline = tvr.parse_baseline(path.read_text(encoding="utf-8")) if path.exists() else None
    seen = {r["run_id"] for r in ledger.load(label=CLONE_LABEL) if r.get("kind") == "run"}
    work = Path(tempfile.mkdtemp(prefix="clone_baseline_"))
    try:
        clone = weekly_burst.fresh_clone(repo, work)
        if clone is None:
            print("refresh: NOT CONFIRMED -- the fresh clone could not be made")
            return 3
        code = _gate_in(clone, gate)
    finally:
        shutil.rmtree(work, onexc=weekly_burst._make_writable_and_retry)
    rows = ledger.load(label=CLONE_LABEL)
    run_id = _newest_run(rows, seen)
    if run_id is None:
        print(f"refresh: NOT CONFIRMED -- the clone's gate (exit {code}) recorded no unit in the ledger")
        return 3
    unit_rows = [r for r in rows if r.get("run_id") == run_id and r.get("kind") == "unit"]
    clone_counts = {str(r["unit"]): int(r.get("spawns") or 0) for r in unit_rows}
    skipped = {str(r["unit"]) for r in unit_rows if r.get("status") == "skip"}
    # A skipped unit's count is its routing overhead: never compared with an entry, here or by the gate.
    measured = {unit: n for unit, n in clone_counts.items() if unit not in skipped}
    clone_tree = unit_rows[0].get("wtree") if unit_rows else None
    # The clone run alone, relabelled, is the capture window for the clone half of the entries.
    full = ledger.load()
    try:
        # The vendored capture still owns the flake and hermetic fields; the unit entries are set here.
        primary, _ = tvr.update_baseline(baseline, full, cfg, allow_additions, tvr.fix_marks(repo))
    except tvr.ConfigError as exc:
        print(f"refresh: {exc}")
        return 3
    high = primary_high(full, cfg.label)
    base, _ = base_units(repo)
    old = base if base is not None else (baseline or {}).get("units", {})
    units, notes = new_entries(old, clone_counts, high, allow_additions, skipped)
    over = tree_dependent(measured, high, units, cfg.host_unit)
    if over:
        tree, _ = gate_evidence.tree_hash(repo)
        if tree:
            save_record(tree, clone_tree, measured, records)
        print("refresh: FAIL -- the baseline is unchanged:\n  " + "\n  ".join(over))
        return 1
    # runtime-write-exempt: the tracked baseline file is the refresh's output, the change a lane commits
    path.write_text(json.dumps({**primary, "units": units}, indent=2) + "\n", encoding="utf-8")
    tree, reason = gate_evidence.tree_hash(repo)
    if not tree:
        print(f"refresh: NOT CONFIRMED -- the baseline was written but the tree could not be hashed ({reason})")
        return 3
    save_record(tree, clone_tree, measured, records, units)
    print("\n".join(notes + [f"refresh: {len(units)} units from {len(clone_counts)} fresh-clone counts; "
                             f"commit {path.relative_to(repo).as_posix()}"]))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Spawn-budget baselines measured in a fresh clone.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    ref = sub.add_parser("refresh", help="re-take the spawn baselines from a fresh clone of HEAD")
    ref.add_argument("--allow-additions", action="store_true", help="record units the baseline has no entry for")
    ref.add_argument("--repo", type=Path, default=REPO)
    args = parser.parse_args(argv)
    return refresh(args.repo.resolve(), args.allow_additions)


if __name__ == "__main__":
    sys.exit(main())
