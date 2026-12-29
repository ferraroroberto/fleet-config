"""Tests for standalone suite discovery (tests/acceptance/standalone_dispatch.py).

A suite is a file: adding `tests/<area>/test_x.py` runs it with no table edit. Over throwaway test trees it
proves a new file is found and named after its stem, a legacy name wins over the stem, a skipped file and a
skipped folder are left out, two files wanting one unit name and a list entry naming a missing file are loud
errors; over this repo it proves the two chief suites that once had no row run, every unit name the baseline
held still exists, no file under tests/ is silently dropped, and each skip carries its reason.

Run: `.venv/Scripts/python.exe tests/acceptance/run_history/test_standalone_discovery.py` from the repo root (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

from acceptance import standalone_dispatch as sd  # noqa: E402

_h = CheckHarness()
check = _h.check


def refused(**kwargs) -> str:
    try:
        sd.discover(**kwargs)
    except ValueError as exc:
        return str(exc)
    return ""


root = Path(tempfile.mkdtemp(prefix="standalone_discovery_"))
try:
    for rel in ("area/test_new.py", "area/test_old_name.py", "area/sub/test_deep.py", "area/skipme/test_inside.py",
                "area/test_skipped.py", "area/helper.py", "other/test_new_too.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("", encoding="utf-8")
    rows = dict((rel, name) for name, rel in sd.discover(root, legacy={"area/test_old_name.py": "kept_name"},
                                                         skipped={"area/skipme/": "a folder", "area/test_skipped.py": "a file"}))
    check(rows == {"area/sub/test_deep.py": "deep", "area/test_new.py": "new", "area/test_old_name.py": "kept_name",
                   "other/test_new_too.py": "new_too"}, f"a new file is found and named after its stem ({rows})")
    check(list(rows) == sorted(rows), "the suites run in file order")

    (root / "other" / "test_new.py").write_text("", encoding="utf-8")
    clash = refused(root=root, legacy={}, skipped={})
    check("'new' is taken by area/test_new.py and other/test_new.py" in clash and "_LEGACY_UNIT_NAMES" in clash,
          f"two files wanting one unit name fail loudly, naming both ({clash})")
    check(refused(root=root, legacy={"other/test_new.py": "other_new"}, skipped={}) == "",
          "an entry for one of them settles the clash")
    check("gone/test_missing.py" in refused(root=root, legacy={"gone/test_missing.py": "x"}, skipped={}),
          "a legacy entry naming a file that is not there fails")
    check("gone/test_skipped.py" in refused(root=root, legacy={}, skipped={"gone/test_skipped.py": "why"}),
          "a skip entry naming a file that is not there fails")
finally:
    remove_dir(root)

# ---- this repo ----
found = dict((rel, name) for name, rel in sd._STANDALONE_UNIT_CHECKS)
check(found.get("unit/chief_ops/test_lane_rows.py") == "lane_rows" and found.get("unit/chief_ops/test_rails_columns.py") == "rails_columns",
      "the two chief suites that had no row now run")
check(len(set(found.values())) == len(found), "every unit name is unique")

baseline = json.loads((REPO / ".ratchets" / "test-value.json").read_text(encoding="utf-8"))["units"]
legacy_names = set(sd._LEGACY_UNIT_NAMES.values())
check(legacy_names <= set(baseline), f"a legacy name is a unit the baseline already holds ({sorted(legacy_names - set(baseline))})")

on_disk = {p.relative_to(sd.TESTS).as_posix() for p in sd.TESTS.rglob("test_*.py")}
dropped = sorted(rel for rel in on_disk - set(found) if not sd.skip_reason(rel))
check(not dropped, f"no test file is dropped without a reason ({dropped})")
check(all(why.strip() for why in sd._NOT_STANDALONE.values()), "every skip states its reason")
check(not any(rel in found for rel in sd._NOT_STANDALONE if not rel.endswith("/")), "a skipped file is not also run here")
check(all(test_file not in found for _label, test_file, _why in sd.WEEKLY_SUITES), "the weekly suites run only in the weekly burst")

_h.report_and_exit("test_standalone_discovery")
