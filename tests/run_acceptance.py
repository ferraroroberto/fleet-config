"""Drive each hook with a sample payload and assert the expected exit code.

Run from the repo root (invoke the resolved Python path directly — a bare
``py``/``python`` is not reliably on ``PATH`` on this machine):
    E:/sample/fleet-config/.venv/Scripts/python.exe tests/run_acceptance.py

Exit 0 if all cases pass, 1 otherwise. Prints a single line per case.

The units recorded as fast run first (`acceptance/run_history/fast_tier.py`). If any of them fails, the run
stops there, lists every fast failure and exits 1; `--no-fail-fast` runs everything anyway, for diagnosis.

The units run side by side in worker processes, slowest first (`acceptance/run_history/parallel.py`); the ones
named in `acceptance/run_history/shared_state.py` run one at a time beside them. `--serial` runs every unit in this
process, one after another, and `--workers N` sets the count the core count and the current load otherwise decide.

The whole run holds the box-wide load lock (`skills/_lib/box_lock.py`) in
shared mode: other gates run alongside it, but a CPU-burn proof waits for it
to finish, and it waits for a running burn (bounded; a timeout fails the run
with the holder named rather than gating on a starved box).

This is the thin dispatcher (fleet-config#502): it sums every check module
under `tests/acceptance/` and prints one summary line. Each module owns one
concern the pre-split 3287-line file used to mix together — the hook-payload
acceptance matrix + foreign-harness parity (`hook_matrix`), architecture/
fleet-map freshness guards (`architecture_guards`), the static AST spawn-flag
scanner (`spawn_scanner`), the hooks/ <-> skills/_lib tree-independence gate
(`tree_boundary`), the duplicate/unused-code ratchet (`static_ratchet_gate`),
the README-size and docs history-marker ratchet (`docs_ratchet_gate`), the
file/function/directory-size and root-layout ratchet (`structure_ratchet_gate`), the
issue-reference-in-comment ratchet (`comment_ratchet_gate`), the instruction-file
lint ratchet (`instruction_ratchet_gate`), the stale-doc-reference ratchet
(`doc_refs_ratchet_gate`), the unreferenced-definition ratchet
(`dead_code_ratchet_gate`), the fleet-convention rule ratchet
(`conventions_ratchet_gate`), the request-budget ratchet
(`request_budget_ratchet_gate`), the glossary ratchet
(`glossary/glossary_ratchet_gate`), the personal-data ratchet
(`personal_data/personal_data_ratchet_gate`), the security ratchet
(`security/security_ratchet_gate`), the start-here ratchet
(`start_here/start_here_ratchet_gate`), the runtime-write ratchet and the snapshot/probe
bracket around the whole run (`runtime_write/runtime_write_ratchet_gate`), the
fleet-scope enumeration guard (`fleet_scope_guard`), the ratchet and skills
index drift check (`docs_index/`), the foreign-tool-id-leak
scanner (`tool_id_leak_scanner`), and the
standalone pure-logic test-file dispatch layer (`standalone_dispatch`).

The substantive per-hook unit-check functions are the `checks_*` modules, one
per domain (fleet-config#680, finishing the #502 split that left them piled in
a single 2681-line `unit_checks.py`): `checks_context_filter`, `checks_notify`,
`checks_guards`, `checks_session_state`, `checks_cross_agent`,
`checks_capture`, `checks_skill_helpers`, continued in the `guard_checks/`,
`notify_checks/` and `prose_guards/` subpackages. Adding a check means one new function
in the module that owns its domain, plus one `plan.run_unit()` line in the
phase function below that runs its domain.

Shared plumbing (REPO/HOOKS/PYTHON resolution, `run()`/`assert_exit()`,
`_Checker`, `_subprocess_unit_check`) lives in `tests/acceptance/shared.py`,
imported by every module above.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from pathlib import Path
from typing import Iterator, List, Mapping, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "_lib"))

import box_lock  # noqa: E402
from acceptance.architecture_guards import (  # noqa: E402
    _advisory_semantics_check,
    _config_map_check,
    _description_cap_check,
    _docs_links_check,
    _fleet_gate_check,
    _fleet_membership_drift_check,
    _fleet_toml_check,
    _fleet_toml_layout_check,
    _installer_symmetry_check,
    _mermaid_check,
    _projects_toml_contract_check,
    _readme_layout_check,
    _settings_sync_split_check,
    _settings_template_sync_check,
)
from acceptance.checks_capture import (  # noqa: E402
    _conversation_capture_unit_checks,
    _conversation_index_unit_checks,
    _work_summary_unit_checks,
)
from acceptance.checks_context_filter import _context_filter_unit_checks  # noqa: E402
from acceptance.checks_cross_agent import (  # noqa: E402
    _codex_hooks_config_check,
    _copilot_statusline_utf8_check,
    _hook_transport_utf8_check,
    _session_state_agent_adapter_unit_checks,
)
from acceptance.checks_dispatch import _hook_dispatch_checks  # noqa: E402
from acceptance.checks_git_globals import _git_globals_unit_checks  # noqa: E402
from acceptance.checks_guards import (  # noqa: E402
    _bash_cmdexe_syntax_guard_unit_checks,
    _block_askuserquestion_chief_unit_checks,
    _branch_before_edit_guard_unit_checks,
    _gh_body_file_guard_unit_checks,
    _secret_scan_gh_unit_checks,
    _telegram_file_reply_guard_unit_checks,
    _tier23_hooks_unit_checks,
    _warn_channel_unit_checks,
)
from acceptance.checks_notify import (  # noqa: E402
    _notify_board_link_unit_checks,
    _notify_chief_routing_unit_checks,
    _notify_chunking_unit_checks,
    _notify_classify_unit_checks,
    _notify_complete_unit_checks,
    _notify_media_group_unit_checks,
    _notify_message_ids_unit_checks,
    _notify_routing_unit_checks,
    _notify_send_unit_checks,
)
from acceptance.checks_session_state import (  # noqa: E402
    _chief_handover_sessionstart_unit_checks,
    _chief_steer_convention_unit_checks,
    _index_lock_sessionstart_unit_checks,
    _lib_detect_project_unit_checks,
    _session_state_unit_checks,
)
from acceptance.checks_skill_helpers import (  # noqa: E402
    _learning_log_unit_checks,
    _restart_webapp_unit_checks,
    _scheduled_skill_timeouts_named_check,
)
from acceptance.comment_ratchet_gate import _comment_ratchet_check  # noqa: E402
from acceptance.conventions_ratchet_gate import _conventions_ratchet_check  # noqa: E402
from acceptance.dead_code_ratchet_gate import _dead_code_ratchet_check  # noqa: E402
from acceptance.dead_function_gate import _dead_function_unit_check  # noqa: E402
from acceptance.doc_refs_ratchet_gate import _doc_refs_ratchet_check  # noqa: E402
from acceptance.docs_index.index_drift_checks import _docs_index_check  # noqa: E402
from acceptance.docs_ratchet_gate import _docs_ratchet_check  # noqa: E402
from acceptance.fleet_map.fleet_contracts_checks import _fleet_contracts_check  # noqa: E402
from acceptance.fleet_map.fleet_guide_checks import _fleet_guide_check  # noqa: E402
from acceptance.fleet_map.sweep_spawn_checks import _sweep_spawn_check  # noqa: E402
from acceptance.fleet_map.webapp_port_guard import _webapp_port_check  # noqa: E402
from acceptance.fleet_scope_guard import _fleet_scope_guard_check  # noqa: E402
from acceptance.glossary.glossary_ratchet_gate import _glossary_ratchet_check  # noqa: E402
from acceptance.guard_checks.attribution_scan_checks import (
    _attribution_scan_unit_checks,  # noqa: E402
)
from acceptance.guard_checks.chief_waiter_checks import _chief_waiter_stop_unit_checks  # noqa: E402
from acceptance.guard_checks.lane_background_checks import _lane_background_unit_checks  # noqa: E402
from acceptance.guard_checks.lane_compact_checks import _lane_compact_unit_checks  # noqa: E402
from acceptance.guard_checks.ratchet_after_edit_checks import (
    _ratchet_after_edit_unit_checks,  # noqa: E402
)
from acceptance.guard_checks.restart_cmd_checks import (  # noqa: E402
    _restart_cmd_registry_check,
    _restart_cmd_unit_checks,
)
from acceptance.guard_checks.safe_kill_checks import (  # noqa: E402
    _safe_kill_force_push_unit_checks,
    _safe_kill_git_bypass_unit_checks,
    _safe_kill_scheduled_restart_checks,
    _safe_kill_template_port_checks,
)
from acceptance.guard_checks.secret_read_checks import _secret_read_unit_checks  # noqa: E402
from acceptance.guard_checks.venv_guard_checks import (  # noqa: E402
    _venv_cd_prefix_guard_unit_checks,
    _venv_git_clean_guard_unit_checks,
    _venv_junction_guard_unit_checks,
    _venv_primary_guard_unit_checks,
)
from acceptance.hook_matrix import run_hook_matrix  # noqa: E402
from acceptance.instruction_ratchet_gate import (  # noqa: E402
    _instruction_delta_check,
    _instruction_ratchet_check,
)
from acceptance.notify_checks.codex_attention_checks import (  # noqa: E402
    _codex_attention_chief_unit_checks,
    _codex_attention_unit_checks,
    _codex_native_probe_unit_checks,
)
from acceptance.notify_checks.network_isolation_checks import (  # noqa: E402
    _notify_network_isolation_unit_checks,
)
from acceptance.personal_data.personal_data_ratchet_gate import (  # noqa: E402
    _personal_data_ratchet_check,
)
from acceptance.prose_guards.skill_rule_checks import (  # noqa: E402
    _acceptance_audit_wiring_check,
    _chief_wake_check,
    _gate_evidence_wiring_check,
    _issue_comments_read_check,
    _manual_compact_never_gated_check,
    _skill_doc_links_check,
    _skill_git_rules_check,
    _unattended_worktree_mandate_check,
)
from acceptance.request_budget.request_budget_ratchet_gate import (  # noqa: E402
    _request_budget_ratchet_check,
)
from acceptance.run_env.git_config import (  # noqa: E402
    _git_global_config_check,
    isolated_global_config,
)
from acceptance.run_env.temp_dir import (  # noqa: E402
    _temp_dir_leak_check,
    isolated_temp_dir,
)
from acceptance.run_history import capacity, shared_state, unit_worker  # noqa: E402
from acceptance.run_history.fast_tier import (  # noqa: E402
    Plan,
    fast_units,
    recorded_medians,
    report_early_stop,
)
from acceptance.run_history.parallel import Pool  # noqa: E402
from acceptance.run_history.tally import Tally  # noqa: E402
from acceptance.runtime_write.runtime_write_ratchet_gate import (  # noqa: E402
    SNAPSHOT,
    _runtime_write_probe_check,
    _runtime_write_ratchet_check,
    _runtime_write_snapshot_check,
    state_dir_redirected,
)
from acceptance.security.security_ratchet_gate import _security_ratchet_check  # noqa: E402
from acceptance.shared import seed_fleet_list_env  # noqa: E402
from acceptance.single_home_gate import _single_home_unit_check  # noqa: E402
from acceptance.spawn_scanner import (  # noqa: E402
    _git_wrapper_unit_check,
    _merge_wrapper_unit_check,
    _no_window_unit_check,
    _origin_slug_wrapper_unit_check,
)
from acceptance.standalone_dispatch import _STANDALONE_UNIT_CHECKS  # noqa: E402
from acceptance.start_here.start_here_ratchet_gate import _start_here_ratchet_check  # noqa: E402
from acceptance.static_ratchet_gate import _static_ratchet_check  # noqa: E402
from acceptance.structure_ratchet_gate import _structure_ratchet_check  # noqa: E402
from acceptance.system_map_coverage import _system_map_coverage_check  # noqa: E402
from acceptance.test_value.clone_parity_gate import _clone_spawn_parity_check  # noqa: E402
from acceptance.test_value.test_value_ratchet_gate import _test_value_ratchet_check  # noqa: E402
from acceptance.tree_boundary import _hooks_tree_boundary_check  # noqa: E402
from acceptance.wire_checks.tool_id_leak_scanner import _tool_id_leak_unit_check  # noqa: E402
from fleet_core import gate_stage  # noqa: E402
from unit_history import ledger  # noqa: E402

_RATCHET_CHECKS = (
    _static_ratchet_check, _docs_ratchet_check, _structure_ratchet_check, _comment_ratchet_check,
    _instruction_ratchet_check, _instruction_delta_check, _doc_refs_ratchet_check, _dead_code_ratchet_check,
    _conventions_ratchet_check, _runtime_write_ratchet_check, _request_budget_ratchet_check,
    _glossary_ratchet_check, _personal_data_ratchet_check, _start_here_ratchet_check,
    _security_ratchet_check,
)
# One named home per shared behaviour, no private copies: the single-home scan and
# the git global-option walk it points at. The dead-function scan keeps the home
# from filling with helpers nothing calls.
_SINGLE_HOME_CHECKS = (_single_home_unit_check, _git_globals_unit_checks, _dead_function_unit_check)


def _run_hook_checks(plan: Plan) -> None:
    """The per-hook unit checks, in the order the gate lists them."""
    # ---- hook-payload acceptance matrix + foreign-harness (Grok) parity ----
    plan.run_unit(run_hook_matrix)

    # ---- hook_dispatch.py: one process answers as its hooks' own did (#1274) ----
    plan.run_unit(_hook_dispatch_checks)

    # ---- context filter hook JSON + fixture eval ----
    # run_unit3: three of its cases probe integrations installed *outside* this
    # repo (~/.codex hooks junction, the copilot hook, the agy plugin). A
    # machine without one of them cannot establish the fact, so it reports as
    # skipped instead of folding into the pass count (fleet-config#679).
    plan.run_unit3(_context_filter_unit_checks)

    # ---- notify_send unit checks (pure / no network) ----
    plan.run_unit(_notify_send_unit_checks)

    # ---- notify_send sendMediaGroup path (fleet-config#976) ----
    plan.run_unit(_notify_media_group_unit_checks)
    plan.run_unit(_notify_message_ids_unit_checks)

    # ---- Codex PermissionRequest + conservative Stop attention routing ----
    plan.run_unit(_codex_attention_unit_checks)
    plan.run_unit(_codex_attention_chief_unit_checks)
    plan.run_unit(_codex_native_probe_unit_checks)

    # ---- notify_on_idle mention-construction unit checks ----
    plan.run_unit(_notify_chunking_unit_checks)

    # ---- notify_on_idle classify / session-link / idle-suppression ----
    plan.run_unit(_notify_classify_unit_checks)

    # ---- notify_on_idle Fleet-Board deep link (fleet-config#242) ----
    plan.run_unit(_notify_board_link_unit_checks)

    # ---- notify_on_idle chief-managed routing (fleet-config#443) ----
    plan.run_unit(_notify_chief_routing_unit_checks)

    # ---- block_askuserquestion_chief: enforce, don't just discourage (fleet-config#463) ----
    plan.run_unit(_block_askuserquestion_chief_unit_checks)

    # ---- chief_waiter_stop: a chief turn end needs an armed waiter (fleet-config#1715) ----
    plan.run_unit(_chief_waiter_stop_unit_checks)

    # ---- lane_compact: a dispatched lane hands off and compacts at its context threshold ----
    plan.run_unit(_lane_compact_unit_checks)

    # ---- lane_background: a dispatched lane may not end its turn on its own running task ----
    plan.run_unit(_lane_background_unit_checks)

    # ---- telegram_file_reply_guard: files only to the sender's private chat (fleet-config#1478) ----
    plan.run_unit(_telegram_file_reply_guard_unit_checks)

    # ---- _lib.detect_project: worktree-sibling cwd resolution (fleet-config#471) ----
    plan.run_unit(_lib_detect_project_unit_checks)

    # ---- chief_handover_sessionstart pure logic + end-to-end (fleet-config#442) ----
    plan.run_unit(_chief_handover_sessionstart_unit_checks)
    plan.run_unit(_index_lock_sessionstart_unit_checks)

    # ---- chief steer convention: retired `CHIEF - ` marker + what replaced it (fleet-config#622) ----
    plan.run_unit(_chief_steer_convention_unit_checks)

    # ---- session_state board-row persistence (fleet-config#91) ----
    plan.run_unit(_session_state_unit_checks)

    # ---- session_state_codex / session_state_pi adapters (fleet-config#349) ----
    plan.run_unit(_session_state_agent_adapter_unit_checks)

    # ---- notify_complete deterministic message assembly + resolver ----
    plan.run_unit(_notify_complete_unit_checks)

    # ---- work_summary roll-up block + per-file table (pure, no gh) ----
    plan.run_unit(_work_summary_unit_checks)

    # ---- notify category -> chat routing (issue #139) ----
    plan.run_unit(_notify_routing_unit_checks)
    plan.run_unit(_notify_network_isolation_unit_checks)

    # ---- conversation_capture session-dedup logic ----
    plan.run_unit(_conversation_capture_unit_checks)

    # ---- conversation capture/index config-driven routing + indexing ----
    plan.run_unit(_conversation_index_unit_checks)


def _run_guard_checks(plan: Plan) -> None:
    """The restart helper and the blocking and nudging guard hooks."""
    # ---- restart_and_verify_webapp restart-strategy + recovery hint ----
    plan.run_unit(_restart_webapp_unit_checks)
    plan.run_unit(_scheduled_skill_timeouts_named_check)  # #1306

    # ---- safe_kill_guard: force-push blocks on the pushed ref (#562) ----
    plan.run_unit(_safe_kill_force_push_unit_checks)
    plan.run_unit(_safe_kill_git_bypass_unit_checks)  # #1303
    plan.run_unit(_safe_kill_template_port_checks)  # #2281
    plan.run_unit(_safe_kill_scheduled_restart_checks)  # #2154
    plan.run_unit(_attribution_scan_unit_checks)  # #1914
    plan.run_unit(_venv_junction_guard_unit_checks)

    # ---- venv_discipline rule 5 + destructive-action audit trail ----
    plan.run_unit(_venv_primary_guard_unit_checks)
    plan.run_unit(_venv_git_clean_guard_unit_checks)
    plan.run_unit(_venv_cd_prefix_guard_unit_checks)

    # ---- _lib.warn: the nudge lands on a channel the model reads (#681) ----
    plan.run_unit(_warn_channel_unit_checks)

    # ---- gh_body_file_guard: warn-only stdout assertions ----
    plan.run_unit(_gh_body_file_guard_unit_checks)

    # ---- secret_scan_guard: gh issue/PR bodies before they post (#959) ----
    plan.run_unit(_secret_scan_gh_unit_checks)

    # ---- secret_scan_guard: printing reads of untracked secret files ----
    plan.run_unit(_secret_read_unit_checks)

    # ---- bash_cmdexe_syntax_guard: block + warn assertions (#264, #385) ----
    plan.run_unit(_bash_cmdexe_syntax_guard_unit_checks)

    # ---- Tier 2/3 hooks: docs-guard env override + warn-hook stdout (issue #158) ----
    plan.run_unit(_tier23_hooks_unit_checks)

    # ---- ratchet_after_edit: per-file ratchet nudge after each edit (#2418) ----
    plan.run_unit(_ratchet_after_edit_unit_checks)

    # ---- branch_before_edit_guard: real temp git repos/worktrees x launcher env, target-path resolution (fleet-config#464) ----
    plan.run_unit(_branch_before_edit_guard_unit_checks)


def _run_suite_checks(plan: Plan) -> None:
    """The standalone test-file suites, then the skill helpers that ride with them."""
    # ---- standalone pure-logic test-file dispatch: every tests/**/test_*.py
    # acceptance/standalone_dispatch.py discovers -- a new suite is the file, with no
    # table, wrapper, import or registration line here ----
    for _label, _test_file in _STANDALONE_UNIT_CHECKS:
        # Three-state like run_unit3: a suite that exits shared.SKIP_EXIT could
        # not establish its facts (missing toolchain) and lands in Skipped, not
        # in a bare `OK` that verified nothing (fleet-config#679).
        plan.run_suite(_label, _test_file)

    # ---- learning-log report.py pure helpers (.claude/skills/learning-log) ----
    plan.run_unit(_learning_log_unit_checks)


def _run_repo_guards(plan: Plan) -> None:
    """Fleet-map freshness, the fleet registry, skill-prose rules and the docs inventory."""
    # ---- system-map: fleet ↔ data ↔ doc coverage (architecture/) ----
    plan.run_unit3(_system_map_coverage_check)

    # ---- system-map: per-repo .fleet.toml aggregation + anti-staleness ----
    # run_unit3: only fleet-config's own card is gated here. The fleet-wide
    # freshness checks read sibling checkouts no commit in this repo controls,
    # so they report as skipped rather than failing this gate (fleet-config#562).
    plan.run_unit3(_fleet_toml_check)
    plan.run_unit(_advisory_semantics_check)

    # ---- system-map: no card description past two lines (#1250) ----
    plan.run_unit(_description_cap_check)
    plan.run_unit(_fleet_toml_layout_check)

    # ---- projects.toml is the fleet-membership list: no repo on disk may be
    # missing from it (fleet-config#640). run_unit3: skipped, not passed, when
    # there is no fleet beside this checkout to compare against.
    plan.run_unit3(_fleet_membership_drift_check)

    # ---- a .fleet.toml port has a matching webapp_port in the example; an
    # unread sibling declaration counts as skipped (fleet-config#2368).
    plan.run_unit3(_webapp_port_check)

    # ---- an active repo needs a recognised gate, or it is dormant. Advisory:
    # the inputs are sibling checkouts (fleet-config#562).
    plan.run_unit3(_fleet_gate_check)

    # ---- the sweeps over sibling checkouts cost the same however big the fleet is ----
    plan.run_unit(_sweep_spawn_check)

    # ---- the machine-local registry and its tracked example agree ----
    plan.run_unit(_projects_toml_contract_check)

    # ---- every restart_cmd names a module, class and call signature that exist ----
    plan.run_unit(_restart_cmd_unit_checks)
    plan.run_unit3(_restart_cmd_registry_check)

    # ---- system-map: Mermaid companion render (render_mermaid.py) freshness ----
    plan.run_unit(_mermaid_check)
    plan.run_unit(_fleet_contracts_check)
    plan.run_unit(_fleet_guide_check)
    plan.run_unit(_unattended_worktree_mandate_check)

    # ---- no skill deletes an index.lock or merge-commits a PR (#1243) ----
    plan.run_unit(_skill_git_rules_check)

    # ---- acceptance audited per criterion, unverifiable its own state (#958) ----
    plan.run_unit(_acceptance_audit_wiring_check)

    # ---- gate evidence bound to a tree hash, never 'green this session' (#957) ----
    plan.run_unit(_gate_evidence_wiring_check)

    # ---- the chief wakes on worker turn-end events (#999) ----
    plan.run_unit(_chief_wake_check)

    # ---- an operator-typed /compact is never gated (#1052) ----
    plan.run_unit(_manual_compact_never_gated_check)

    # ---- issue-reading skill steps also read comments ----
    plan.run_unit(_issue_comments_read_check)

    # ---- config-map: introspected config.data.js freshness + whatchanged, and the
    # system-map week-over-week 'what changed' diff (whatchanged.py) ----
    # run_unit3: the freshness half sweeps sibling repos, so it reports as
    # skipped rather than failing this gate — same reason as #562's fleet_toml.
    plan.run_unit3(_config_map_check)

    # ---- install.ps1 / uninstall.ps1 mirror each other (fleet-config#681) ----
    plan.run_unit(_installer_symmetry_check)

    # ---- README Layout tree is an exhaustive inventory (fleet-config#565) ----
    plan.run_unit(_readme_layout_check)

    # ---- relative docs/ markdown links resolve (fleet-config#1515) ----
    plan.run_unit(_docs_links_check)

    # ---- skill links into docs/ are absolute and resolve ----
    plan.run_unit(_skill_doc_links_check)

    # ---- docs/ratchets.md and docs/agents/skills.md agree with .fleet.toml, the gates,
    # the baselines, the vendored rule registries and the skill directories ----
    plan.run_unit(_docs_index_check)


def _run_wiring_checks(plan: Plan) -> None:
    """Agent hook wiring and transports, settings sync, spawn conventions and the ratchets."""
    # ---- Codex hook wiring: direct Python commands with bounded timeouts ----
    plan.run_unit(_codex_hooks_config_check)

    # ---- both hook transports keep non-ASCII payloads exact (fleet-config#912) ----
    # run_unit3: without Windows PowerShell the shim half cannot run -- skipped.
    plan.run_unit3(_hook_transport_utf8_check)

    # ---- Copilot hook wiring + statusline keep non-ASCII stdin exact (fleet-config#913) ----
    plan.run_unit3(_copilot_statusline_utf8_check)

    # ---- settings: live ~/.claude/settings.json ⊇ template hook wiring ----
    # run_unit3: this check has a third state (skipped, when the live file is
    # absent, or pending merge when a template hook's module is not live yet)
    # that must never fold into Total/Failed (fleet-config#501, #942).
    plan.run_unit3(_settings_template_sync_check)
    # The pending-merge split it rests on, pinned against a throwaway hooks dir (#942).
    plan.run_unit(_settings_sync_split_check)

    # ---- Windows console suppression on every runtime spawn (#399 / #412) ----
    plan.run_unit(_no_window_unit_check)

    # ---- every runtime `git` spawn routes through run_git (#667 / #677) ----
    plan.run_unit(_git_wrapper_unit_check)

    # ---- every scripted `gh pr merge` goes through `ui_proof merge` (#2215) ----
    plan.run_unit(_merge_wrapper_unit_check)

    # ---- no runtime file hand-rolls its own GitHub-remote-URL regex ----
    plan.run_unit(_origin_slug_wrapper_unit_check)

    # ---- no hook names a foreign harness's own tool id outside edit_events.py (#1558) ----
    plan.run_unit(_tool_id_leak_unit_check)

    # ---- baseline ratchets: duplicate/unused code (#1514), README + docs history
    # markers (#1542), file/function/directory size + root layout (#1549) ----
    # run_unit, not run_unit3: exit 3 (could not establish the count) is a failure
    # here, never a skip -- see static_ratchet_gate's docstring.
    for _ratchet in (*_SINGLE_HOME_CHECKS, *_RATCHET_CHECKS):
        plan.run_unit(_ratchet)

    # ---- fleet enumeration routes obey the dormant switch or are allow-listed (#1548) ----
    # run_unit: a dedicated check, never a skip-able standalone_dispatch row.
    plan.run_unit(_fleet_scope_guard_check)

    # ---- hooks/ never imports across into skills/_lib (fleet-config#564) ----
    plan.run_unit(_hooks_tree_boundary_check)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="The acceptance gate.")
    parser.add_argument("--no-fail-fast", action="store_true",
                        help="run every unit even when a fast one failed, for diagnosis")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--serial", action="store_true", help="run every unit in this process, one after another")
    how.add_argument("--workers", type=int, help="units to run at once (default: from the cores and the load)")
    how.add_argument("--worker", type=int, help=argparse.SUPPRESS)  # started by Pool, never by hand
    args = parser.parse_args(argv)
    if args.workers is not None and args.workers < 1:
        parser.error("--workers must be at least 1")
    if args.worker is not None:
        plan = Plan()
        _run_checks(plan)
        return unit_worker.serve(plan.steps(), args.worker)
    try:
        with box_lock.held(box_lock.SHARED, "fleet-config",
                           report=lambda line: print(line, flush=True)):
            return _run_all(not args.no_fail_fast, 0 if args.serial else args.workers)
    except box_lock.BoxLockTimeout as exc:
        # The checks never ran, so nothing is known about the tree: exit 3, not a red run.
        print(f"UNKNOWN  box_load_lock: {exc}; the acceptance run did not start, this is not a failed check")
        return box_lock.TIMEOUT_EXIT


@contextlib.contextmanager
def _worker_pool(plan: Plan, workers: Optional[int], medians: Mapping[str, float]) -> Iterator[Optional[Pool]]:
    """The run's workers, `workers` of them or as many as the machine has room for; None for a serial run (0)."""
    if workers == 0:
        yield None
        return
    unknown = shared_state.unknown_rows(plan.steps())
    if unknown:
        raise ValueError(f"shared_state.SERIAL_UNITS names units this gate does not have: {', '.join(unknown)}")
    how = "as asked"
    if workers is None:
        cores, busy = os.cpu_count() or 1, capacity.cpu_busy()
        workers = capacity.worker_count(cores, busy)
        how = f"{cores} cores, " + ("load unknown" if busy is None else f"{busy:.0%} busy")
    print(f"Parallel run: {workers} workers ({how}); {len(shared_state.SERIAL_UNITS)} units share state and run "
          "one at a time", flush=True)
    command = [sys.executable, str(Path(__file__).resolve()), "--worker"]
    with Pool(command, workers, os.environ, shared_state.SERIAL_UNITS, medians) as pool:
        yield pool


def _run_all(fail_fast: bool, workers: Optional[int]) -> int:
    # Taken before any check or worker starts: no run one of them starts may write this gate's stage.
    stage_file = gate_stage.take()
    seed_fleet_list_env()
    tally = Tally()
    plan = Plan()
    _run_checks(plan)
    # A run narrowed to named units is already short, and its caller wants each of them run.
    narrowed = bool(os.environ.get(ledger.ONLY_ENV, "").strip())
    # Read before the state dir is redirected: the timings are in the machine's own ledger.
    medians = {} if narrowed else recorded_medians(ledger.load())
    fast = fast_units(medians)
    stages = [*plan.block_names(fast), "closing checks"]

    def enter(name: str) -> None:
        gate_stage.stage(name, stages.index(name) + 1, len(stages), stage_file)

    # Every check's git works on a copy of the global config: none can write the user's.
    with isolated_global_config():
        # The runtime write bracket spans every check, so a log or state file any of
        # them leaves under a code folder fails the probe by name.
        tally.run_unit(_runtime_write_snapshot_check)
        try:
            # Every check runs with its in-process state dir and temp folder isolated, so live
            # state stays untouched and any leftover temp folder is attributed by unit.
            # The pool copies the environment first: each worker isolates its own temp folder and state dir.
            with _worker_pool(plan, 0 if narrowed else workers, medians) as pool, \
                    state_dir_redirected(), isolated_temp_dir():
                stopped = plan.run(tally, fast, fail_fast, pool, enter)
                if stopped:
                    report_early_stop(stopped)
                enter("closing checks")
                # After every other check, so a temp folder left by any of them is seen.
                tally.run_unit(_temp_dir_leak_check)
            # After every other check, so a global config write by any of them is seen.
            tally.run_unit(_git_global_config_check)
            # Last but the probe: it reads this run's live unit and spawn reports, so every other unit is in them,
            # and the machine's unit ledger, coverage map and fresh-clone counts, which live in the real state dir.
            # They judge a whole run, so after an early stop there is nothing for them to read.
            if not stopped:
                tally.run_unit(_clone_spawn_parity_check)
                tally.run_unit(_test_value_ratchet_check)
            tally.run_unit(_runtime_write_probe_check)
        finally:
            SNAPSHOT.unlink(missing_ok=True)

    print()
    if stopped:
        print(f"EARLY STOP  {stopped}")
    for name in tally.failed_units:
        print(f"FAILED UNIT  {name}")
    for name in tally.partly_units:
        print(f"PARTLY RUN  {name}")
    if stopped:
        print("This run is a failure, never a pass: fix these and run the gate again, or add --no-fail-fast to see "
              "the slower units too")
    print(f"Total: {tally.total} | Failed: {tally.failures} | Skipped: {tally.skipped} | Partly run: {len(tally.partly_units)}")
    return 0 if tally.failures == 0 and not stopped else 1


def _run_checks(plan: Plan) -> None:
    _run_hook_checks(plan)
    _run_guard_checks(plan)
    _run_suite_checks(plan)
    _run_repo_guards(plan)
    _run_wiring_checks(plan)


if __name__ == "__main__":
    sys.exit(main())
