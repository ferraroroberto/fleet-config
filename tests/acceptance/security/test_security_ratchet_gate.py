"""Tests for tests/acceptance/security/security_ratchet_gate.py.

The exit-code mapping, the check function with the script's run stubbed, and one
end-to-end pass over a throwaway git tree with ruff listed (fast, no network): a new
High finding fails naming its rule and file, removing it passes again, and a listed
scanner that cannot be found is exit 3 (NOT RUN), never a pass. The script's own
detection rules are the scaffold's tests and are not repeated here.

Run: `<root>/.venv/Scripts/python.exe tests/acceptance/security/test_security_ratchet_gate.py`  (also invoked by tests/run_acceptance.py)
"""
# test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from functools import partial
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
from acceptance.security import security_ratchet_gate as gate  # noqa: E402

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
assert_check_function(gate, "_security_ratchet_check", check, finding="ruff:S323 app.py:3")

_ratchet = partial(run_ratchet, gate)

CLEAN = "import ssl\n\nCONTEXT = ssl.create_default_context()\n"
UNVERIFIED = "import ssl\n\nCONTEXT = ssl._create_unverified_context()\n"
TABLE = '[security_ratchet]\nenabled = true\ntools = [{tools}]\nrequirements = []\n'


def _without_scanner(name: str) -> dict:
    """This environment with every `PATH` folder that holds `name` removed, so the
    script cannot find it on `PATH` (it also looks beside its interpreter, where this
    repo's venv keeps no scanner but ruff)."""
    env = dict(os.environ)
    keep = [d for d in env.get("PATH", "").split(os.pathsep) if d and not shutil.which(name, path=d)]
    env["PATH"] = os.pathsep.join(keep)
    return env


tmp = Path(tempfile.mkdtemp(prefix="security-ratchet-gate-"))
try:
    run_git(tmp, "init", "-q", check=check)
    fleet = tmp / ".fleet.toml"
    fleet.write_text(TABLE.format(tools='"ruff"'), encoding="utf-8")
    app = tmp / "app.py"
    app.write_text(CLEAN, encoding="utf-8")
    run_git(tmp, "add", "-A", check=check)

    code, out = _ratchet(tmp, "--init")
    check(code == 0, f"--init baselines the clean tree, got {code}: {out}")
    app.write_text(UNVERIFIED, encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 1 and "S323" in out and "app.py" in out,
          f"a new High finding beyond the baseline fails naming rule and file, got {code}: {out}")
    app.write_text(CLEAN, encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 0, f"removing the finding passes again, got {code}: {out}")

    fleet.write_text(TABLE.format(tools='"ruff", "pip-audit"'), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", gate.MODULE, "--root", str(tmp)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, timeout=120, env=_without_scanner("pip-audit"),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    check(proc.returncode == 3 and "NOT RUN" in out,
          f"a listed scanner that cannot be found is exit 3 (NOT RUN), got {proc.returncode}: {out}")
finally:
    remove_dir(tmp)

_h.report_and_exit("test_security_ratchet_gate")
