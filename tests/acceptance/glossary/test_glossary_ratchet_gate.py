"""Tests for tests/acceptance/glossary/glossary_ratchet_gate.py.

The exit-code mapping, the check function with the script's run stubbed, and one
end-to-end pass over a throwaway git tree: a new avoided word fails naming the file
and reverting passes again, and a missing fleet glossary is exit 3. The script's own
detection rules are the scaffold's tests and are not repeated here.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/acceptance/glossary/test_glossary_ratchet_gate.py`  (also invoked by tests/run_acceptance.py)
"""
# test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold

from __future__ import annotations

import sys
import tempfile
from functools import partial
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
from acceptance.glossary import glossary_ratchet_gate as gate  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import run_git  # noqa: E402
from ratchet_gate_fixtures import (  # noqa: E402
    assert_check_function,
    assert_exit_mapping,
    run_ratchet,
)
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

assert_exit_mapping(gate, check)
assert_check_function(gate, "_glossary_ratchet_check", check, finding="notes.md:1: [avoided-word] `gizmo`")

_ratchet = partial(run_ratchet, gate)

tmp = Path(tempfile.mkdtemp(prefix="glossary-ratchet-gate-"))
try:
    run_git(tmp, "init", "-q", check=check)
    (tmp / ".fleet.toml").write_text("[glossary_ratchet]\nenabled = true\n", encoding="utf-8")
    (tmp / "docs").mkdir()
    glossary = tmp / "docs" / "fleet-glossary.md"
    glossary.write_text("# Words\n\n**Widget**: A thing.\\\n_Avoid_: gizmo\n", encoding="utf-8")
    notes = tmp / "notes.md"
    notes.write_text("A widget.\n", encoding="utf-8")
    run_git(tmp, "add", "-A", check=check)

    code, out = _ratchet(tmp, "--init")
    check(code == 0, f"--init baselines the tree, got {code}: {out}")
    notes.write_text("A gizmo.\n", encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 1 and "notes.md" in out and "gizmo" in out,
          f"a new avoided word fails naming the file and the word, got {code}: {out}")
    notes.write_text("A widget.\n", encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 0, f"reverting passes again, got {code}: {out}")
    glossary.unlink()
    code, out = _ratchet(tmp)
    check(code == 3, f"a missing fleet glossary exits 3 (NOT CONFIRMED), got {code}: {out}")
finally:
    remove_dir(tmp)

_h.report_and_exit("test_glossary_ratchet_gate")
