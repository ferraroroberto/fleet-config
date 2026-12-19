"""Tests for tests/acceptance/start_here/start_here_ratchet_gate.py.

The exit-code mapping, the check function with the script's run stubbed, and one
end-to-end pass over a throwaway git tree: a missing guide page fails naming the
page, adding it passes again, and an unreadable page is exit 3. The script's own
detection rules are the scaffold's tests and are not repeated here.

Run: `<root>/.venv/Scripts/python.exe tests/acceptance/start_here/test_start_here_ratchet_gate.py`  (also invoked by tests/run_acceptance.py)
"""
# test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold

from __future__ import annotations

import sys
import tempfile
from functools import partial
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
from acceptance.start_here import start_here_ratchet_gate as gate  # noqa: E402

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
assert_check_function(gate, "_start_here_ratchet_check", check, finding="pages-present: docs/start-here.md")

_ratchet = partial(run_ratchet, gate)

START_PAGE = (
    "# Start here\n\n## 1. Install\n\n```powershell\nrun it\n```\n\n"
    "- **Check:** it prints a version.\n- **If it fails:** run it again.\n\n"
    "## For an agent\n\nWork the steps in order.\n"
)

tmp = Path(tempfile.mkdtemp(prefix="start-here-ratchet-gate-"))
try:
    run_git(tmp, "init", "-q", check=check)
    (tmp / ".fleet.toml").write_text("[start_here_ratchet]\nenabled = true\n", encoding="utf-8")
    (tmp / "docs").mkdir()
    (tmp / "README.md").write_text("# App\n\nInstall: [start here](docs/start-here.md).\n", encoding="utf-8")
    (tmp / "docs" / "start-here.md").write_text(START_PAGE, encoding="utf-8")
    quick = tmp / "docs" / "quick-reference.md"
    quick.write_text("# Quick reference\n\nHow it works.\n", encoding="utf-8")
    run_git(tmp, "add", "-A", check=check)

    code, out = _ratchet(tmp, "--init")
    check(code == 0, f"--init baselines the tree, got {code}: {out}")
    quick.unlink()
    code, out = _ratchet(tmp)
    check(code == 1 and "docs/quick-reference.md" in out,
          f"a missing quick reference beyond the baseline fails naming the page, got {code}: {out}")
    quick.write_text("# Quick reference\n\nHow it works.\n", encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 0, f"adding the page passes again, got {code}: {out}")
    quick.write_bytes(b"\xff\xfe\x00bad")
    code, out = _ratchet(tmp)
    check(code == 3 and "NOT CONFIRMED" in out, f"an unreadable page exits 3 (NOT CONFIRMED), got {code}: {out}")
finally:
    remove_dir(tmp)

_h.report_and_exit("test_start_here_ratchet_gate")
