"""Tests for tests/acceptance/personal_data/personal_data_ratchet_gate.py.

The exit-code mapping, the check function with the script's run stubbed, and one
end-to-end pass over a throwaway git tree with a synthetic term list: a new finding
fails naming the file and the rule but not the matched text, reverting passes again,
and a missing term list is exit 3. The script's own detection rules are the
scaffold's tests and are not repeated here.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/acceptance/personal_data/test_personal_data_ratchet_gate.py`  (also invoked by tests/run_acceptance.py)
"""
# test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold

from __future__ import annotations

import os
import sys
import tempfile
from functools import partial
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
from acceptance.personal_data import personal_data_ratchet_gate as gate  # noqa: E402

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
assert_check_function(gate, "_personal_data_ratchet_check", check, finding="notes.md:1: [term-name]")

_ratchet = partial(run_ratchet, gate)

TERM = "zzsyntheticterm"
TERM_KEYS = ("names", "handles", "emails", "domains", "apps")

tmp = Path(tempfile.mkdtemp(prefix="personal-data-ratchet-gate-"))
terms = Path(tempfile.mkdtemp(prefix="personal-data-terms-")) / "terms.toml"
saved = os.environ.get("PERSONAL_DATA_TERMS")
try:
    terms.write_text("".join(f'{k} = {[TERM] if k == "names" else []}\n' for k in TERM_KEYS), encoding="utf-8")
    os.environ["PERSONAL_DATA_TERMS"] = str(terms)
    run_git(tmp, "init", "-q", check=check)
    # A handle no tracked text holds, so `handle-default` is measured in a tree with no origin remote.
    terms.write_text(terms.read_text(encoding="utf-8").replace("handles = []", 'handles = ["zzsynthetichandle"]'),
                     encoding="utf-8")
    (tmp / ".fleet.toml").write_text("[personal_data_ratchet]\nenabled = true\n", encoding="utf-8")
    notes = tmp / "notes.md"
    notes.write_text("Nobody here.\n", encoding="utf-8")
    run_git(tmp, "add", "-A", check=check)

    code, out = _ratchet(tmp, "--init")
    check(code == 0, f"--init baselines the tree, got {code}: {out}")
    notes.write_text(f"Ask {TERM}.\n", encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 1 and "notes.md:1: [term-name]" in out and TERM not in out,
          f"a new finding fails by file, line and rule without the matched text, got {code}: {out}")
    notes.write_text("Nobody here.\n", encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 0, f"reverting passes again, got {code}: {out}")
    os.environ["PERSONAL_DATA_TERMS"] = str(terms.with_name("absent.toml"))
    code, out = _ratchet(tmp)
    check(code == 3 and "NOT CONFIRMED" in out, f"no term list exits 3 (NOT CONFIRMED), got {code}: {out}")
finally:
    if saved is None:
        os.environ.pop("PERSONAL_DATA_TERMS", None)
    else:
        os.environ["PERSONAL_DATA_TERMS"] = saved
    remove_dir(tmp)
    remove_dir(terms.parent)

_h.report_and_exit("test_personal_data_ratchet_gate")
