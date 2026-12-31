"""Standalone test-file discovery: every `tests/**/test_*.py` is one unit of the acceptance gate.

A suite is a file that runs as its own process and exits 0 (pass), `SKIP_EXIT` (could not establish its
facts) or anything else (fail); `acceptance.shared._subprocess_unit_check` runs it and the gate reports it as
one check, so a suite's own internal check count never leaks into `run_acceptance.py`'s total.

Adding a suite is adding the file: the glob finds it and names its unit after the file, without the `test_`
prefix. Nothing here is edited, and nothing in `run_acceptance.py`. The two lists below are for the exceptions:

  `_LEGACY_UNIT_NAMES`  the unit names the ledger, the test-value baseline and `gate_routing` already hold
                        for files whose name is not their stem. A new file never needs an entry; a rename
                        would turn the unit into a new one with no history.
  `_NOT_STANDALONE`     a file the glob must not run here, with the reason: another check owns it.

A unit name taken by two files and an entry naming a file that does not exist are loud errors, so neither
list rots.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Tuple

from acceptance.shared import REPO
from acceptance.weekly.units import WEEKLY_SUITES

TESTS = REPO / "tests"

# test file, relative to tests/ -> the unit name it has always run under.
_LEGACY_UNIT_NAMES: Dict[str, str] = {
    "unit/chief_ops/test_admission.py": "chief_admission",
    "unit/chief_ops/test_board_and_delivery.py": "chief_ops_board",
    "unit/chief_ops/test_dispatch.py": "chief_ops_dispatch",
    "unit/chief_ops/test_dispatch_repo_hold.py": "chief_dispatch_repo_hold",
    "unit/chief_ops/test_doctor.py": "chief_doctor",
    "unit/chief_ops/drain/test_drain.py": "chief_drain",
    "unit/chief_ops/drain/test_drain_intake.py": "chief_drain_intake",
    "unit/chief_ops/drain/test_drain_triggers.py": "chief_drain_triggers",
    "unit/chief_ops/test_folder_trust.py": "chief_folder_trust",
    "unit/chief_ops/test_heal.py": "chief_heal",
    "unit/chief_ops/test_launcher_origin.py": "chief_launcher_origin",
    "unit/chief_ops/test_launcher_scheme.py": "chief_launcher_scheme",
    "unit/chief_ops/test_proposals.py": "chief_proposals",
    "unit/chief_ops/test_session_commands.py": "chief_ops_sessions",
    "unit/chief_ops/test_stop_mark.py": "chief_stop_mark",
    "unit/chief_ops/test_verify_and_verdicts.py": "chief_ops_verify",
    "unit/chief_plan/test_journal.py": "chief_journal",
    "unit/chief_plan/test_parked_kind.py": "chief_plan_parked_kind",
    "unit/chief_plan/test_prune.py": "chief_plan_prune",
    "unit/claude_progress/test_command_and_stream.py": "claude_progress_stream",
    "unit/claude_progress/test_delivery_checks.py": "claude_progress_delivery",
    "unit/claude_progress/test_reap_read_only_search.py": "scheduled_runner_reap",
    "unit/claude_progress/test_retry.py": "claude_progress_retry",
    "unit/claude_progress/test_run_outcome.py": "claude_progress_run_outcome",
    "unit/claude_progress/test_stall_and_ceiling.py": "claude_progress_stall",
    "unit/design_lint/test_color_scheme_contract.py": "design_lint_color_scheme",
    "unit/design_lint/test_contracts_core.py": "design_lint_contracts_core",
    "unit/design_lint/test_dark_fills_contract.py": "design_lint_dark_fills",
    "unit/design_lint/test_filing.py": "design_lint_filing",
    "unit/design_lint/test_icon_contracts.py": "design_lint_icons",
    "unit/design_lint/test_layout_contracts.py": "design_lint_layout",
    "unit/design_lint/test_modal_hit_target_contracts.py": "design_lint_modal",
    "unit/design_lint/test_page_foot_contract.py": "design_lint_page_foot",
    "unit/design_lint/test_rendered_only.py": "design_lint_rendered",
    "unit/design_lint/test_tokens.py": "design_lint_tokens",
    "unit/design_lint/test_vendored_and_exceptions.py": "design_lint_vendored",
    "unit/design_lint/test_web_page.py": "design_lint_web_page",
    "unit/design_review/test_component_rules_and_evaluate.py": "design_review_evaluate",
    "unit/design_review/test_overlay_fit.py": "design_review_overlay_fit",
    "unit/design_review/test_plan_and_e2e.py": "design_review_plan",
    "unit/design_review/test_rubric_and_nav_rules.py": "design_review_rubric",
    "unit/design_review/test_walk.py": "design_review_walk",
    "unit/design_review/test_web_page.py": "design_review_web",
    "unit/grokbot/test_attention.py": "grokbot_attention",
    "unit/grokbot/test_audit.py": "grokbot_audit",
    "unit/grokbot/test_relay.py": "grokbot_relay",
    "unit/grokbot/test_status.py": "grokbot_status",
    "unit/grokbot/test_switch.py": "grokbot_switch",
    "unit/prompt_audit/test_evals_and_contracts.py": "prompt_audit_evals",
    "unit/prompt_audit/test_lint_and_inventory.py": "prompt_audit_lint",
    "unit/repo/merge_state/test_merge_wait.py": "merge_state_wait",
    "unit/repo/test_fleet_dirs.py": "fleet_dirs",
    "unit/repo/test_fleet_toml.py": "fleet_toml_reader",
    "unit/slides/test_build_catalog.py": "slides_build_catalog",
    "unit/slides/test_component_request.py": "slides_component_request",
    "unit/slides/test_lint_deck.py": "slides_lint_deck",
    "unit/slides/test_rebase_deck.py": "slides_rebase_deck",
    "unit/weekly_burst/test_burst.py": "weekly_burst",
    "unit/weekly_burst/test_burst_bounds.py": "weekly_burst_bounds",
    "unit/worktree_claim/test_claim_and_landing.py": "worktree_claim_decisions",
    "unit/worktree_claim/test_git_backed_cli.py": "worktree_claim_git_cli",
    "unit/worktree_claim/test_runtime_copy.py": "worktree_claim_runtime_copy",
}

# test file or folder prefix, relative to tests/ -> why the glob does not run it as a standalone suite.
_NOT_STANDALONE: Dict[str, str] = {
    "acceptance/test_value/test_value_ratchet_gate.py":
        "its own gate stage, which fails exit 3 as NOT CONFIRMED where a suite's exit 3 would read as a skip",
    "api/security/test_security_contract.py":
        "a pytest module (the package's contract checks import pytest, which the gate's stdlib venv lacks); run it with `python -m pytest tests/api/security`",
    "fixtures/": "target files of the design-review browser fixture, not suites of this repo",
}
# The weekly suites are run by the burst (tests/run_weekly_units.py), never on every change.
_NOT_STANDALONE.update({test_file: "run weekly by the burst, never per change" for _label, test_file, _why in WEEKLY_SUITES})


def skip_reason(rel: str, skipped: Dict[str, str] = _NOT_STANDALONE) -> str:
    """Why the glob leaves `rel` alone, or an empty string when it runs as a standalone suite."""
    return next((why for key, why in skipped.items() if rel == key or (key.endswith("/") and rel.startswith(key))), "")


def discover(root: Path = TESTS, legacy: Dict[str, str] = _LEGACY_UNIT_NAMES,
             skipped: Dict[str, str] = _NOT_STANDALONE) -> Tuple[Tuple[str, str], ...]:
    """`(unit name, test file relative to root)` for every standalone suite under `root`, sorted by file."""
    found = sorted(p.relative_to(root).as_posix() for p in root.rglob("test_*.py"))
    unused = sorted(k for k in list(legacy) + [s for s in skipped if not s.endswith("/")] if k not in found)
    if unused:
        raise ValueError(f"standalone discovery lists files that do not exist: {', '.join(unused)}")
    rows = []
    taken: Dict[str, str] = {}
    for rel in found:
        if skip_reason(rel, skipped):
            continue
        name = legacy.get(rel) or Path(rel).stem.removeprefix("test_")
        if name in taken:
            raise ValueError(f"unit name {name!r} is taken by {taken[name]} and {rel}: give {rel} its own name "
                             f"in _LEGACY_UNIT_NAMES")
        taken[name] = rel
        rows.append((name, rel))
    return tuple(rows)


_STANDALONE_UNIT_CHECKS: Tuple[Tuple[str, str], ...] = discover()
