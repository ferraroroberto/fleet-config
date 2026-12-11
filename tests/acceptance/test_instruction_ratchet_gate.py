"""Tests for tests/acceptance/instruction_ratchet_gate.py.

Four layers:
  1. exit-code mapping, pure -- 0 passes; 1, 2 and 3 all fail; 3 is NOT CONFIRMED
     and never a SKIP, which is what `shared.SKIP_EXIT` would make of it under
     `_subprocess_unit_check`.
  2. the check function itself, with the script's run stubbed -- the reported
     line and the (failures, total) it hands the gate.
  3. the acceptance criteria end to end on a throwaway git tree with the real
     script -- a baselined hit passes, a new rule hit in `CLAUDE.md` fails naming
     the file and the rule and reverting passes again, a hit inside a code fence
     does not count, and an unclosed fence is exit 3.
  4. this repo's own S-04 config -- `repeated_text_exclude` is exactly the
     `[vendored]` docs, and under it a repeat between two authored files still
     fails while text shared with a vendored page does not.

The script's own rule set is the scaffold's tests/test_instruction_ratchet.py and
is not repeated here. The script needs only git and the stdlib, so there is no
prerequisite to skip over.

Lives under tests/acceptance/ because the flat tests/ directory is baselined in
`.ratchets/structure.json` and takes no new module.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/acceptance/test_instruction_ratchet_gate.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
import tomllib
from functools import partial
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "tests"))
from acceptance import instruction_ratchet_gate as gate  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import run_git  # noqa: E402
from ratchet_gate_fixtures import (  # noqa: E402
    assert_check_function,
    assert_exit_mapping,
    run_ratchet,
)

_h = CheckHarness()
check = _h.check


# ---- 1. exit-code mapping, 2. the check function with the script's run stubbed ----

assert_exit_mapping(gate, check)
assert_check_function(gate, "_instruction_ratchet_check", check, finding="CLAUDE.md: R-03 2 hit(s), baseline 1")


# ---- 3. end to end, the real script on a throwaway git tree ----

_ratchet = partial(run_ratchet, gate)


tmp = Path(tempfile.mkdtemp(prefix="instruction-ratchet-gate-"))
try:
    run_git(tmp, "init", "-q", check=check)
    (tmp / ".fleet.toml").write_text("[instruction_ratchet]\nenabled = true\n", encoding="utf-8")
    doc = tmp / "CLAUDE.md"
    doc.write_text("# Rules\n\nDouble-check your answer before replying.\n", encoding="utf-8")
    run_git(tmp, "add", "-A", check=check)

    code, out = _ratchet(tmp)
    check(code == 1, f"enabled but no baseline file fails, got {code}: {out}")
    code, out = _ratchet(tmp, "--init")
    check(code == 0, f"--init baselines the tree, got {code}: {out}")
    code, out = _ratchet(tmp)
    check(code == 0, f"a clean tree passes against its baseline, got {code}: {out}")

    # A second hit of the same rule in a baselined file fails by file and rule.
    doc.write_text("# Rules\n\nDouble-check your answer before replying.\n\nRe-verify your work afterwards.\n",
                   encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 1 and "CLAUDE.md" in out and "R-03" in out,
          f"a new rule hit fails naming the file and the rule, got {code}: {out}")
    doc.write_text("# Rules\n\nDouble-check your answer before replying.\n", encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 0, f"reverting passes again, got {code}: {out}")

    # A phrase inside a fenced code block is an example, not an instruction.
    doc.write_text("# Rules\n\nDouble-check your answer before replying.\n\n```\nRe-verify your work.\n```\n",
                   encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 0, f"a hit inside a code fence does not count, got {code}: {out}")

    # Could not measure -> exit 3, never 0: an unclosed fence would hide every
    # line below it.
    doc.write_text("# Rules\n\n```\nDouble-check your answer before replying.\n", encoding="utf-8")
    code, out = _ratchet(tmp)
    check(code == 3 and "CLAUDE.md" in out,
          f"an unclosed fence exits 3 (NOT CONFIRMED) naming the file, got {code}: {out}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)


# ---- 4. this repo's S-04 config, in-process with the git listing stubbed ----

fleet_toml = (REPO / ".fleet.toml").read_text(encoding="utf-8")
fleet = tomllib.loads(fleet_toml)
vendored_docs = {e["dest"] for e in fleet["vendored"].values()
                 if e["dest"].startswith("docs/") and e["dest"].endswith(".md")}
excluded = set(fleet["instruction_ratchet"].get("repeated_text_exclude", []))
check(excluded == vendored_docs,
      "[instruction_ratchet] repeated_text_exclude is exactly the [vendored] docs/ pages: "
      f"add {sorted(vendored_docs - excluded)}, remove {sorted(excluded - vendored_docs)}")

spec = importlib.util.spec_from_file_location("instruction_ratchet", gate.SCRIPT)
ratchet = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ratchet
spec.loader.exec_module(ratchet)

shared = "every session pays for restated words so a page points at the one place that owns them\n"
vendored_doc = "docs/conventions-ratchet.md"
tmp = Path(tempfile.mkdtemp(prefix="instruction-ratchet-repeat-"))
try:
    (tmp / "docs").mkdir()
    ratchet.tracked_files = lambda _root: ["docs/authored.md", vendored_doc]
    cfg = ratchet.parse_config(fleet_toml)
    compared = [ratchet.Doc("global-CLAUDE.md", "claude-md", shared, len(shared))]

    (tmp / vendored_doc).write_text(shared, encoding="utf-8")
    (tmp / "docs" / "authored.md").write_text("Unrelated text.\n", encoding="utf-8")
    hits = ratchet.repeat_hits(tmp, cfg, compared)
    check(not hits, f"text shared with a vendored page is no repeat, got {hits}")

    (tmp / "docs" / "authored.md").write_text(shared, encoding="utf-8")
    found = ratchet.repeat_hits(tmp, cfg, compared).get("global-CLAUDE.md", [])
    check(len(found) == 1 and found[0].rule == "S-04" and "docs/authored.md" in found[0].text,
          f"a repeat between two authored files still fails S-04, got {found}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

_h.report_and_exit("test_instruction_ratchet_gate")
