"""Ratchet stages: one row per `fleet-ratchets` ratchet the gate runs as one check.

Each row becomes `_<name>_ratchet_check()`, which runs `fleet_ratchets.<name>_ratchet`
against this repo and fails on any non-zero exit. What each ratchet measures and how to
clear a hit is in docs/ratchets.md.

Deliberately checks of their own, not rows in `standalone_dispatch`: that table runs a
file through `shared._subprocess_unit_check`, which reads exit `shared.SKIP_EXIT` (3) as
SKIP, and 3 is what a ratchet exits when it could not establish its facts (git or a
scanner unusable, a file it cannot read or parse). Here 3 fails as NOT CONFIRMED, as does
every other non-zero exit.

No stage is path-routed: every count needs the whole tree. The interpreter is
`sys.executable`, the venv python that launched the run, which is the one that has ruff
and the package.

The stages with more than a row of wiring live elsewhere: the runtime-write ratchet
(`runtime_write/`, a snapshot and probe around the whole run) and the test-value ratchet
(`test_value/`, which reads this run's live reports).
"""
from __future__ import annotations

import contextlib
import importlib
import io
import subprocess
import sys
import traceback
from dataclasses import dataclass
from typing import Callable, Dict, Sequence, Tuple

from acceptance.shared import REPO, _Checker, run_ratchet_module

sys.path.insert(0, str(REPO / "skills" / "_lib"))
from instruction_delta import delta as delta_mod  # noqa: E402


@dataclass(frozen=True)
class Stage:
    """One ratchet's wiring. `timeout_s` only turns a hung child into NOT CONFIRMED."""

    name: str
    timeout_s: int
    passed: str
    failed: str
    unconfirmed: str
    # Run the module's `main` in the gate's own interpreter, so the stage's only spawns are the
    # ratchet's git calls (each bounded by the script; nothing bounds the run as a whole).
    in_process: bool = False

    @property
    def module(self) -> str:
        return f"fleet_ratchets.{self.name}_ratchet"

    def classify_exit(self, code: int) -> Tuple[bool, str]:
        """`(ok, label)` for one script exit code. Only 0 passes; 3 is its own
        failing state and never reads as a pass or a skip."""
        labels = {
            0: self.passed,
            1: f"{self.failed} (or the baseline is missing)",
            2: f"bad [{self.name}_ratchet] table, baseline or arguments",
            3: f"NOT CONFIRMED -- {self.unconfirmed}",
        }
        return code == 0, labels.get(code, f"unexpected exit {code}")


_ROWS = (
    # The script bounds each detector at 600 s itself; this only has to outlast two of them.
    Stage("static", 1300, "no new duplicate block or unused import", "NEW finding",
          "a detector could not run, so nothing was checked"),
    Stage("docs", 120, "no README growth and no new history marker in the docs",
          "README grew or a doc gained a history marker", "the markers could not be counted, so nothing was checked"),
    Stage("structure", 180, "no new or grown file, function or directory offender and the root layout matches",
          "a file, function or directory offender is new or grew, or the root layout is off",
          "the structure could not be measured, so nothing was checked"),
    Stage("comment", 120, "no file carries more issue references in comments than its baseline",
          "a file gained an issue reference in a comment", "the comments could not be scanned, so nothing was checked"),
    # Reads one file in light of another (`AGENTS.md` decides who reads a `CLAUDE.md`).
    Stage("instruction", 120, "no instruction file has more rule hits than its baseline or passes its size cap",
          "an instruction file gained a rule hit or passed its size cap",
          "the instruction files could not be measured, so nothing was checked"),
    Stage("doc_refs", 120, "no doc names a path, module or link that does not exist beyond its baseline",
          "a doc names a path, module or link that does not exist",
          "the doc references could not be resolved, so nothing was checked"),
    Stage("dead_code", 120, "no function, class or method nothing refers to beyond its baseline",
          "a function, class or method nothing refers to",
          "the references could not be resolved, so nothing was checked"),
    Stage("conventions", 0, "no convention rule has a file count above its baseline",
          "a convention rule count rose above its baseline", "the tree could not be scanned, so nothing was checked",
          in_process=True),
    Stage("request_budget", 120, "no request-budget rule count above its baseline", "a request-budget rule count rose",
          "the sources could not be read through, so nothing was checked"),
    Stage("glossary", 120, "no avoided word beyond its baseline", "a new avoided word or a glossary problem",
          "the tree or a glossary could not be read, so nothing was checked"),
    Stage("personal_data", 180, "no personal data beyond its baseline", "new personal data",
          "a rule had no term list or the tree could not be read, so this is not a pass"),
    Stage("start_here", 60, "both guide pages present, linked and filled in, or the repo is exempt",
          "a guide page problem beyond its baseline",
          "a start page or the README could not be read, so nothing was checked"),
    # Mostly Semgrep, which takes several times longer on a box running other gates (over 9 minutes seen).
    Stage("security", 1500, "no blocking finding beyond the baseline", "a blocking security finding beyond the baseline",
          "a listed scanner did not run, or a new finding could not be judged"),
    Stage("port_host", 120, "no port or host literal beyond its baseline", "a new port or host literal",
          "the sources could not be read, so nothing was checked"),
    # The script bounds the smoke itself (`timeout_s`); this only has to outlast it and two tree reads.
    Stage("clean_tree", 360, "starting the repo writes nothing into the work tree beyond its baseline",
          "the start smoke wrote into the work tree",
          "the start smoke or git could not be observed, so nothing was checked"),
)

STAGES: Dict[str, Stage] = {row.name: row for row in _ROWS}


def run_here(argv: Sequence[str], **_run_options: object) -> subprocess.CompletedProcess:
    """`argv` (interpreter, `-m`, module, args) run as the module's `main` in this process,
    shaped like `subprocess.run`. A run that raises is exit 3, NOT CONFIRMED."""
    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        try:
            code = importlib.import_module(argv[2]).main(list(argv[3:]))
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 3
        except Exception:
            traceback.print_exc()
            code = 3
    return subprocess.CompletedProcess(list(argv), code, output.getvalue(), "")


def _check_of(name: str) -> Callable[[], Tuple[int, int]]:
    """The gate check of one row, under the unit name the run ledger and baselines know it by."""
    stage = STAGES[name]

    def check() -> Tuple[int, int]:
        return run_ratchet_module(stage.module, stage.timeout_s, stage.classify_exit,
                                  run=run_here if stage.in_process else None)

    check.__name__ = check.__qualname__ = f"_{name}_ratchet_check"
    return check


_static_ratchet_check = _check_of("static")
_docs_ratchet_check = _check_of("docs")
_structure_ratchet_check = _check_of("structure")
_comment_ratchet_check = _check_of("comment")
_instruction_ratchet_check = _check_of("instruction")
_doc_refs_ratchet_check = _check_of("doc_refs")
_dead_code_ratchet_check = _check_of("dead_code")
_conventions_ratchet_check = _check_of("conventions")
_request_budget_ratchet_check = _check_of("request_budget")
_glossary_ratchet_check = _check_of("glossary")
_personal_data_ratchet_check = _check_of("personal_data")
_start_here_ratchet_check = _check_of("start_here")
_security_ratchet_check = _check_of("security")
# "_port_host_ratchet_check" test-value-exempt: one row wiring a vendored ratchet, driven by test_ratchet_stages
_port_host_ratchet_check = _check_of("port_host")
_clean_tree_ratchet_check = _check_of("clean_tree")


def _instruction_delta_check() -> Tuple[int, int]:
    """Print the net instruction-line growth of this branch as one gate line.

    Report only: the instruction ratchet caps per-file size and rule hits, this makes the
    growth a visible fact. A base that cannot be resolved is NOT CONFIRMED and fails,
    never a quiet +0.
    """
    check = _Checker()
    result = delta_mod.measure(REPO)
    if isinstance(result, delta_mod.Delta):
        check(delta_mod.render(result), True)
    else:
        check(f"instruction_delta: NOT CONFIRMED -- {result}", False)
    return check.failures, check.total
