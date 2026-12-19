"""Standalone pure-logic test-file dispatch (fleet-config#502, #505).

Split out of the former tests/run_acceptance.py god-module: concern (e) -- one
table (`_STANDALONE_UNIT_CHECKS`) pointing `_subprocess_unit_check`
(shared.py) at each focused `tests/test_*.py` file, each reported as a single
pass/fail check in the acceptance matrix so a standalone suite's own internal
check count never leaks into `run_acceptance.py`'s total. Adding a new
standalone suite is one row here -- no new wrapper function, no new import,
no new run_acceptance.py registration line (fleet-config#505).
"""
from __future__ import annotations

from typing import Tuple

from acceptance.standalone_rows import SPLIT_UNIT_CHECKS

# label, test_file, why-standalone rationale (kept from the pre-#505 wrapper
# docstrings, several of which cite the issue that motivated splitting the
# suite out).
_STANDALONE_UNIT_CHECKS: Tuple[Tuple[str, str, str], ...] = (
    ("pi_policy_coverage", "harness/test_pi_policy_coverage.py",
     "Pi shared decisions and real extension middleware failure/composition boundaries"),
    ("copilot_pin", "harness/test_copilot_pin.py",
     "install.ps1 saves the one configured model as the Copilot CLI default, and no runtime file "
     "starts a Copilot run without passing a model"),
    ("agy_plugin_install", "harness/test_agy_plugin_install.py",
     "install.ps1 resolves directory junctions before calling agy plugin install, reports non-zero "
     "exits as UNKNOWN with blocked incremented, and never overwrites or reports INSTALL on failure"),
    ("usage_outcome", "learning_log/test_usage_outcome.py",
     "learning-log's private 'Shipped and used': used, not used yet and each unknown from seeded logs, new ids "
     "only, the owner-only count, and no usage fact on stdout or in the public inputs"),
    ("lane_log", "lane_log/test_lane_log.py",
     "the per-lane speed log: reds and steers counted for the lane's own repo, branch, session and window, the "
     "merged row written by `active_issue.py remove` (never failing it), the by-model medians, and the public-only "
     "filter with an unreadable repo list as its own state"),
    ("memory_review", "memory_review/test_memory_review.py",
     "/memory-review's helper on a synthetic Claude home: the clear/envelope routing rule, archive moves that "
     "never delete, index edits, the archive log, the owner read-back, and no memory text on stdout"),
    ("inspiration_scan", "inspiration_scan/test_inspiration_scan.py",
     "per-source states, cross-day dedupe, the X launch helper and an escaped digest, on recorded feeds"),
    ("retro_digest", "audit/test_retro_digest.py",
     "the /retro digest holds only counts, tool names, error classes and "
     "repo-relative paths: no prompt text, tool output, absolute path or "
     "private-repo path, and an unreadable transcript is not confirmed rather "
     "than an empty, clean-looking digest"),
    ("retro_adapters", "audit/test_retro_adapters.py",
     "Codex and Pi logs digest to the Claude Code shape with `agent` set, errors "
     "differing only by path or number share a signature, ratchet rules are "
     "captured, and no prompt or tool-output text leaks"),
    ("retro_fleet", "audit/test_retro_fleet.py",
     "the cross-session miner reads only changed logs after the first run, flags a "
     "signature at three sessions in thirty days, counts an unrecognised log as "
     "unmeasured, and puts only counts and signatures on the page"),
    ("rule_proposals", "audit/test_rule_proposals.py",
     "what the audits file instead of cleanup issues -- one issue per rule name, "
     "closed never refiled, capped, dry run writes nothing"),
    ("audit_issue", "audit/test_audit_issue.py",
     "the helper's marker / title-adoption / keep-close logic is testable "
     "on its own"),
    ("fleet_audit_scan", "audit/test_fleet_audit_scan.py",
     "`is_fleet_repo` is testable on its own"),
    ("structure_debt", "acceptance/test_structure_debt.py",
     "the digest's structure-baseline section -- counts and excess per kind, "
     "`not adopted` and `unknown` as their own states, a grown baseline in the "
     "headline and a shrunk one not, and the numbers read from origin's default "
     "branch while the working tree differs (fleet-config#1552)"),
    ("structure_census", "structure_census/test_structure_census.py",
     "the fleet census's definitions, a repo read at origin/main or at an "
     "earlier moment while the working tree differs, a missing checkout as "
     "unknown, and the before-and-after totals"),
    ("near_limit", "structure_census/test_near_limit.py",
     "the digest's near-limit reading -- the band edges, a repo's own limits, "
     "vendored, excluded and generated files left out, `not adopted` and "
     "`unknown` as their own states, and the numbers read from origin's default "
     "branch while the working tree differs"),
    ("gate_coverage", "acceptance/test_gate_coverage.py",
     "the digest's gate-coverage section -- enabled ratchets, conventions "
     "rules and baselined hits per repo, `not adopted` and `unknown` as their "
     "own states, week-over-week change, and the numbers read from origin's "
     "default branch while the working tree differs (fleet-config#1619)"),
    ("gate_enforced", "acceptance/test_gate_enforced.py",
     "the map from each ratchet to the audit checks and prompt-audit lint "
     "rules it enforces, the skip in dead_code_leads and prompt-audit lint for "
     "an adopted repo, and an unknown or non-adopted repo still scanned "
     "(fleet-config#1645)"),
    ("structural_scope", "acceptance/test_structural_scope.py",
     "the structural check's scope (repo-specific, generalizable, "
     "scaffold-owned, n/a; an unreadable scaffold catalog is unknown) and the "
     "deduped scaffold promotion issue per rule name, against a fake gh "
     "(fleet-config#1619)"),
    ("fleet_scope", "repo/test_fleet_scope.py",
     "the architecture_ignore switch across both enumerators and both fleet "
     "sweeps, the loud missing-registry error, and the writer's byte-exact "
     "round trip and refusals run against throwaway registries and fixture repos"),
    ("fleet_gate", "repo/test_fleet_gate.py",
     "each recognised gate form, the unknown states and the dormant skip run "
     "against fixture repos, and a bare package.json is proven not to be a gate"),
    ("repo_preflight", "repo/test_repo_preflight.py",
     "the per-repo availability gate -- classify_repo's ordering, the "
     "repos-vs-issues count split, `unknown` as its own state, and the "
     "statelessness that makes the end-of-run retry re-establish facts "
     "rather than replay a cached verdict -- is testable on its own "
     "against synthetic facts (fleet-config#642)"),
    ("design_sweep_scan", "design_checks/test_design_sweep_scan.py",
     "the fleet-wide web-app gate -- `classify_web_app` over synthetic "
     "trees, the FastAPI-vs-Streamlit disambiguation, and the reuse of "
     "design_lint's token detection -- is testable on its own (fleet-config#180)"),
    ("worktree_side_instance", "repo/test_worktree_side_instance.py",
     "the side-instance staging guards -- the primary-checkout refusal at "
     "boot time (the one step a lane that never runs /issue-start still has "
     "to take), the fail-closed read-safe/write-unsafe config split, and the "
     "machine-global port reservation that makes two lanes exclusive before "
     "either binds -- are testable on their own against temp trees and a "
     "redirected state dir (fleet-config#937)"),
    ("worktree_claim_decisions", "worktree_claim/test_claim_and_landing.py",
     "the claim FSM -- atomic acquire, the worktree fallback when held, "
     "TTL stale-reclaim, and the sibling-path convention -- is testable "
     "on its own, beside `service_probe.py`, the live-service capability "
     "land-primary's fourth guard calls (fleet-config#680)"),
    ("worktree_claim_runtime_copy", "worktree_claim/test_runtime_copy.py",
     "a worktree's runtime twin -- config, .env and port copying, the "
     "naming and primary-checkout refusals, junction targets -- is "
     "testable against temp trees with no git"),
    ("worktree_claim_git_cli", "worktree_claim/test_git_backed_cli.py",
     "the git-backed CLI -- reparse-safe teardown, land-primary, root-config "
     "mirroring and mode -- runs against real temp repos"),
    ("slides_build_catalog", "slides/test_build_catalog.py",
     "the slides component ledger parses to catalog.json with no drift, and propagate keeps the anchored blocks"),
    ("slides_lint_deck", "slides/test_lint_deck.py",
     "a deck's CSS classed as catalog, deck-local or ad-hoc with exit 0/1/2/3, the session-start guard, and the "
     "inventory refused inside a tracked folder"),
    ("slides_component_request", "slides/test_component_request.py",
     "one request per deck-local block from the slide's structure, refusing deck wording, literal values and "
     "unfilled lines, and never overwriting a request"),
    ("slides_rebase_deck", "slides/test_rebase_deck.py",
     "local blocks swapped for catalog blocks by name, all or nothing, and version-only blocks re-stamped"),
    ("runtime_files", "repo/test_runtime_files.py", "the guarded writers refuse a path under a code folder (fleet-config#1949)"),
    ("untrack_guard", "repo/test_untrack_guard.py",
     "a fast-forward keeps every live file the merged range untracks -- "
     "the automation#144 config loss reproduced through land-primary against "
     "a fixture repo, plus the refusal and unknown-ignore paths that must "
     "never lose a file (fleet-config#1086)"),
    ("tray_lifecycle_restart", "repo/tray/test_tray_lifecycle_restart.py",
     "a tray restart passes only when a new process serves HEAD -- the verdict table and `launch -Restart` "
     "against stub version servers, so a surviving old process and an unreadable identity never read as a "
     "pass (fleet-config#1975)"),
    ("tray_lifecycle_checkouts", "repo/tray/test_tray_lifecycle_checkouts.py",
     "a restart from one checkout never passes while another checkout of the same app serves: it refuses "
     "before stopping anything, fails when the other copy comes up serving HEAD, and ignores a listener "
     "bound only to another specific address (fleet-config#2288)"),
    ("tray_lifecycle_spelling", "repo/tray/test_tray_lifecycle_spelling.py",
     "detect and reclaim own a process under either drive spelling and slash style but never a sibling "
     "checkout or another repo, a surviving holder fails the reclaim, and a restart that leaves the "
     "session-host's port out never touches it (fleet-config#2187)"),
    ("tray_lifecycle_reexec", "repo/tray/test_tray_lifecycle_reexec.py",
     "a restart owns the listener a pre-3.14 venv launcher re-execs with the base exe as argv[0] -- by its parent, "
     "on a fresh start, over a running pair and through the port reclaim -- while a child of ours with other "
     "arguments stays not confirmed and the failure prints the command line it judged (project-scaffolding#1194)"),
    ("tray_lifecycle_spare", "repo/tray/test_tray_lifecycle_spare.py",
     "a restart with -SpareMatch keeps a matching grandchild and its own child on the same PIDs, one without "
     "it still stops the whole tree, and an unparsable pattern refuses before anything is stopped "
     "(fleet-config#2393)"),
    ("shell_parse", "hooks/test_shell_parse.py",
     "the shell guards' three tokeniser splits, pinned in tables to what "
     "each guard read before they moved into one `_lib` home, so the move "
     "provably changes nothing a guard refuses (fleet-config#1304)"),
    ("cleanup_fleet_all_flow", "audit/test_cleanup_fleet_all_flow.py",
     "the cleanup-fleet-all workflow script's control flow -- strict lane "
     "seriality, teardown on every terminal path, and halt-on-residue -- is "
     "exercised against the real .js with stubbed agents, so the 2026-07-30 "
     "fan-out cannot be reintroduced silently (fleet-config#518)"),
    ("active_issue", "repo/test_active_issue.py",
     "the helper's tolerant/pruned/concurrent JSON lifecycle and every "
     "workflow path that adds or removes a marker stay reachable from "
     "the one gate"),
    ("session_state_writes", "hooks/test_session_state_writes.py",
     "session_state's atomic-write floor -- temps that name their target and "
     "expire by age (the cleanup a hard-killed writer can never do itself), "
     "and an exhausted retry loop that reports the write it discarded -- sits "
     "below the row-level behaviour checks_session_state.py drives through "
     "hook payloads, and is testable on its own (fleet-config#816)"),
    ("atomic_state_temps", "hooks/test_atomic_state_temps.py",
     "the same target-named, age-swept temp contract for every other writer "
     "into the shared hooks/state/ dir -- codex_attention and active_issue -- "
     "plus prefix scoping that spares a sibling writer's live temp and the "
     "hooks/ vs skills/_lib helper mirror staying in lockstep (fleet-config#864)"),
    ("scheduled_runner", "claude_progress/test_scheduled_runner.py",
     "provider adapters share completion, delivery, retry and owned-cancellation conformance"),
    ("scheduled_runner_reap", "claude_progress/test_reap_read_only_search.py",
     "a run whose only leftovers are read-only search tools is reaped with a "
     "warning and exits by its other evidence; any other or unconfirmed leftover keeps 118"),
    ("restart_outlives_run", "claude_progress/test_restart_outlives_run.py",
     "a restart recipe run through detached_restart.py leaves the scheduled run's owned "
     "job, so the app it starts keeps serving after the run and the run cannot end 118 "
     "for it; the same recipe run plainly stays an owned descendant"),
    ("scheduled_run_hooks", "hooks/test_scheduled_run_hooks.py",
     "the capture hooks' detached indexer triggers stay off inside a scheduled "
     "run -- whose owned job would count the child and turn a delivered run "
     "into exit 118 -- and on interactively, proven through the real runner "
     "(fleet-config#911)"),
    ("claude_progress_stream", "claude_progress/test_command_and_stream.py",
     "command construction, parser filtering/deduplication, stderr "
     "redaction and child exit-code propagation"),
    ("claude_progress_stall", "claude_progress/test_stall_and_ceiling.py",
     "the stall watchdog kills a silent run's whole tree and the CLI "
     "background-wait ceiling is lifted for every child"),
    ("claude_progress_delivery", "claude_progress/test_delivery_checks.py",
     "zero-work and nothing-invoked runs fail, --delivery-check holds, and "
     "the checked-in contract that every run-weekly.bat uses the shared "
     "adapter"),
    ("claude_progress_retry", "claude_progress/test_retry.py",
     "a transient upstream 5xx is retried under the retry policy and each "
     "attempt is judged on its own evidence"),
    ("claude_progress_run_outcome", "claude_progress/test_run_outcome.py",
     "a scheduled run ends in one declared RunState: the golden exit-code table "
     "over every combination of outcome facts, the evidence table, the refused "
     "illegal transitions and the documented exit codes"),
    ("box_lock", "repo/test_box_lock.py",
     "gates share the box load lock and a CPU burn holds it alone, a dead "
     "holder's marker is reclaimed, and an unreadable lock state counts as "
     "held, never free"),
    ("context_purge_check", "audit/test_context_purge_check.py",
     "the purge's mechanical preservation rules -- marked-block "
     "byte-identity and quoted trigger survival in SKILL.md descriptions -- "
     "plus the history pass, which deletes markdown only when the text is "
     "proven to live on an issue (detection, comment round-trip and the "
     "removed-history verdict), and the skip-unchanged ledger's "
     "parse/render/diff core, all testable on their own without gh "
     "(fleet-config#287)"),
    ("context_audit", "audit/test_context_audit.py",
     "/context-audit's skill-description cap gate -- the apostrophe regression "
     "pinned against `chief`'s real pre-fix text (29 reported vs 58 actual), "
     "the fleet-wide scan that finally sees sister repos' descriptions, and the "
     "three-state compliant/over-cap/unmeasured partition -- is testable on its "
     "own against a synthetic multi-repo tree (fleet-config#626)"),
    ("skill_frontmatter", "audit/test_skill_frontmatter.py",
     "every SKILL.md frontmatter this repo ships must parse as YAML, not just "
     "carry a line a regex reads as a description -- the purge wrote one that "
     "the harness dropped while check.py printed PASS (fleet-config#845)"),
    ("config_map_check", "audit/test_config_map_check.py",
     "/config-map step 1 runs only the config-map check, not the full acceptance run that outlived the "
     "job's watchdog, and a stale config.data.js still fails it while a fresh one passes (fleet-config#2018)"),
    ("prompt_audit_lint", "prompt_audit/test_lint_and_inventory.py",
     "/prompt-audit's deterministic half -- exact lint counts on planted and "
     "clean fixtures, file/section audience classification, scaffold and lite "
     "dedup, all four freshness-gate verdicts, the rubric-keyed "
     "skip-unchanged plan, and a digest that never folds unmeasured into "
     "compliant -- against a synthetic fleet, with no gh, fetch, or real "
     "state touched; plus scan-anyway on a changed guide, the one-line chat "
     "ping and the prompt-drift issue routing and backlog merge, and the "
     "skill-structure rules, the coverage check and leads intake, each "
     "failing loudly on malformed input"),
    ("prompt_audit_evals", "prompt_audit/test_evals_and_contracts.py",
     "skill-eval verdict tiers, weekly eval rotation and the rules.md / "
     "sources.toml / vendor-neutrality contracts"),
    ("context_purge_digest", "audit/test_context_purge_digest.py",
     "the per-run digest's rendering layer -- the three-way "
     "probed/not-probed/not-recorded split that keeps an unknown from "
     "rendering as a zero, per-file (not per-repo) probe coverage, the "
     "cost-of-a-lost-directive ranking, partial-run banners that name the "
     "unreached repos, and validate() rejecting run data that would make the "
     "digest lie -- is testable on its own without gh or Telegram "
     "(fleet-config#627)"),
    ("delivery_check_contract", "audit/test_delivery_check_contract.py",
     "the shared digest-delivery post-condition -- /audit-fleet's "
     "pre-refactor exit codes pinned verbatim as a characterization "
     "baseline, /context-purge's strict-when-invoked-bare mode, and the "
     "rule both callers exist to hold: a delivery that cannot be "
     "ESTABLISHED exits non-zero rather than folding into success. Also "
     "exercises claude_progress's DELIVERY_NOT_CONFIRMED sentinel end to "
     "end, since a sentinel that silently stops matching turns a loud "
     "failure into a green run (fleet-config#627, #560)"),
    ("ux_surface", "web_review/test_ux_surface.py",
     "the UX-gate trigger -- `## UX surface` block parsing, brace "
     "expansion, glob->regex, and the diff intersection -- is testable "
     "on its own (fleet-config#195)"),
    ("ui_proof", "web_review/test_ui_proof.py",
     "the visual-proof gate -- n/a without a UX surface, missing / stale / "
     "failing proof named, refusal only where layout_lint is vendored -- "
     "against a temp repo (fleet-config#1707)"),
    ("ui_proof_store", "web_review/test_ui_proof_store.py",
     "the per-repo .proof/ store -- before/after captures kept inside the "
     "worktree until `build --sha` publishes them to the primary, the "
     "self-contained page with and without a layout_lint manifest, several "
     "criteria per state, index.json keyed by PR, the finish gate reading "
     "a built page as fresh, its refusal without the page or on a "
     "tracked/unignored .proof/, and prune by age (fleet-config#1718, #1722)"),
    ("ui_proof_gate", "web_review/test_ui_proof_gate.py",
     "`ui_proof gate`, the merge hook's check -- n/a before any gh call "
     "without a UX surface, the checked-out PR branch judged in place, the "
     "PR's own file list when it is not (a mobile PWA-shell file included), "
     "and every fact it cannot establish reported as GATE=unknown "
     "(fleet-config#1768)"),
    ("ui_proof_judge", "web_review/test_ui_proof_judge.py",
     "`ui_proof judge`, the proof judge before merge -- a doubt (a truncated "
     "label) refused with its text and passing once fixed and judged ok, a "
     "rebuilt page judged again, not_judged passing but never as ok, the "
     "three-round cap, a disputed doubt with its evidence, an unreadable "
     "record as unknown, and a worktree page published to the primary "
     "(fleet-config#2582)"),
    ("ui_proof_merge", "web_review/test_ui_proof_merge.py",
     "`ui_proof merge`, the one scripted `gh pr merge` -- a refused or "
     "unknown gate never reaches gh, a pass merges once in the judged repo, "
     "-R among the gh args is refused, and the owner's logged bypass "
     "(fleet-config#2215)"),
    ("ui_proof_merge_guard", "hooks/test_ui_proof_merge_guard.py",
     "the `gh pr merge` proof hook -- merge parsing incl. -R and cd, only an "
     "explicit GATE=pass passes, unknown/crash/timeout refuse with their own "
     "message, sample payloads through the hook and hook_dispatch, and the "
     "owner's logged bypass (fleet-config#1768)"),
    ("main_commit_guard", "hooks/test_main_commit_guard.py",
     "the default-branch commit hook -- refusal, feature / quick / worktree / detached / first-commit "
     "passes, repo read from cwd / cd / git -C / nested shell, an unreadable branch NOT CONFIRMED, and "
     "the map-refresh marker scoped to its repo and paths, expiring, revocable (fleet-config#1916)"),
    ("ui_proof_capture", "web_review/test_ui_proof_capture.py",
     "`ui_proof capture` -- viewport/theme arguments, the distinct "
     "no-interpreter / no-Playwright / app-unreachable / failed-leg "
     "outcomes, and staging into the checkout's own .proof/ with the "
     "browser child stubbed (fleet-config#1722)"),
    ("deploy_coverage", "e2e/test_deploy_coverage.py",
     "/issue-finish's deploy-coverage gate -- the declared-component "
     "parser (fence-skipping, the four-bullet template), the path-token "
     "filter, the diff-touch matcher, and the three-state "
     "(`yes`/`no`/`unknown`) touch decision -- is testable on its own "
     "(fleet-config#459)"),
    ("e2e_test_audit", "e2e/test_e2e_test_audit.py",
     "the `/e2e-audit` skill's measurement layer -- CI-expectations "
     "e2e-surface parsing, test-dir resolution, near-duplicate-name "
     "clustering, size-outlier and coverage-gap detection -- is testable "
     "on its own (fleet-config#406)"),
    ("e2e_value", "e2e_value/test_e2e_value.py",
     "/e2e-audit's time and failure layer -- progress-log parsing, "
     "per-projection time, buckets, tail, runtime-drift candidates, the "
     "race-candidate rule and the unknown states -- is testable on its own "
     "(fleet-config#1018)"),
    ("html_shot", "web_review/test_html_shot.py",
     "the shared headless-browser measure-then-shoot helper -- shell discovery, "
     "full-Chrome fallback, loopback TLS scoping, URL construction, and the "
     "DIMS-log parser -- is testable on its own (fleet-config#96/#536)"),
    ("docs_shots_plan", "audit/test_docs_shots_plan.py",
     "the `/docs-shots` discovery + diff-intersection layer -- manifest "
     "discovery, source_globs matching, the unmapped-surface heuristic, "
     "and the README-marker precondition check -- is testable on its own "
     "(fleet-config#93)"),
    ("browser_verify", "web_review/test_browser_verify.py",
     "the visual-gate fallback -- iab-preferred backend selection, the "
     "browser-safety launch kwargs, the KEY_VIEWS x light/dark capture "
     "plan, and the distinct capability failures -- is testable on its "
     "own (fleet-config#351)"),
    ("cert_drift", "repo/test_cert_drift.py",
     "the tailnet-cert drift truth table -- LAN-only stays clean, an "
     "already-migrated app stays clean, only a tailnet-reachable "
     "self-signed-only app trips -- is testable on its own (fleet-config#210)"),
    ("design_lint_tokens", "design_lint/test_tokens.py",
     "design_lint's token layer -- spec frontmatter parsing, custom-prop "
     "extraction (P3/comment immunity), alias mapping and adoption "
     "ratios -- is testable on its own (fleet-config#277)"),
    ("design_lint_contracts_core", "design_lint/test_contracts_core.py",
     "design_lint's core contract checks -- the green-switch decision, "
     "focus ring, nav shell, viewport zoom lock, button tiers, theme and "
     "text-size settings, typography -- are testable on their own "
     "(fleet-config#277)"),
    ("design_lint_icons", "design_lint/test_icon_contracts.py",
     "design_lint's icon contracts -- emoji vs Lucide, comment and char-"
     "class immunity, vendored-bundle scope, the app-icon family and "
     "chevron placement -- are testable on their own (fleet-config#284)"),
    ("design_lint_layout", "design_lint/test_layout_contracts.py",
     "design_lint's layout contracts -- nav nesting, the row-height "
     "scale and its false positives, evidence file:line, the native-"
     "checkbox ban -- are testable on their own (fleet-config#843)"),
    ("design_lint_modal", "design_lint/test_modal_hit_target_contracts.py",
     "design_lint's editor-modal, hit-target, chart and async-lifecycle "
     "contracts are testable on their own (fleet-config#307, #342)"),
    ("design_lint_rendered", "design_lint/test_rendered_only.py",
     "design_lint reports only what the app renders -- unserved docs/ and "
     "test pages, console arguments, an inline body Cancel and an accepted "
     "entry across two files -- is testable on its own (fleet-config#2537)"),
    ("design_lint_vendored", "design_lint/test_vendored_and_exceptions.py",
     "design_lint's vendored byte-compare, sibling duplicate detection, "
     "shipped-spec smoke, accepted exceptions and the retired range-tab "
     "are testable on their own (fleet-config#836, #1407)"),
    ("design_lint_filing", "design_lint/test_filing.py",
     "design_lint's filing section -- a repo whose gate blocks a finding "
     "files neither it nor an edited vendored copy, behind copies and "
     "report-only rows stay filed, an unestablished gate files all "
     "(fleet-config#2427)"),
    ("design_lint_page_foot", "design_lint/test_page_foot_contract.py",
     "design_lint's page-foot contract -- a conforming app, a missing "
     "vendored footer, a hand-rolled second build line and an unmounted "
     "or unfilled footer -- is testable on its own"),
    ("design_lint_color_scheme", "design_lint/test_color_scheme_contract.py",
     "design_lint's color-scheme-theme contract -- the vendored base.css "
     "shape, per-element and inline rules, an OS-only declaration, a "
     "missing or wrong override -- is testable on its own"),
    ("design_lint_dark_fills", "design_lint/test_dark_fills_contract.py",
     "design_lint's dark control-fill contract -- a dark --input-bg on the "
     "canvas, chips and badges filled below the card, tracks as a WARN, "
     "light-only and pseudo-class rules skipped, unresolvable fills never "
     "a pass -- is testable on its own"),
    ("design_lint_web_page","design_lint/test_web_page.py",
     "design_lint's web-page surface -- design.web.md token names, the "
     "web-page contract set, no PWA rows, and a missing spec reported as "
     "not_found -- is testable on its own"),
    ("design_review_rubric", "design_review/test_rubric_and_nav_rules.py",
     "design_review's rubric load/validate, spec-token threshold "
     "resolution and the layout, type, action-row and navigation rules "
     "are testable on their own (fleet-config#971)"),
    ("design_review_evaluate", "design_review/test_component_rules_and_evaluate.py",
     "design_review's component, text and layout rules, then evaluate on "
     "the compliant and violating fixtures, determinism and the "
     "unmeasured lattice -- a dead target, failed tab or failed section "
     "is never read as a pass -- are testable on their own (fleet- "
     "config#971)"),
    ("design_review_overlay_fit", "design_review/test_overlay_fit.py",
     "design_review's LAYOUT-11 -- a too-tall sheet fails and a fitting "
     "one passes, a menu past the screen fails, and a dialog that "
     "rendered no box or a step whose overlay never opened is not "
     "confirmed, never a pass -- are testable on their own (fleet- "
     "config#2110)"),
    ("design_review_plan", "design_review/test_plan_and_e2e.py",
     "design_review's plan resolution, the missing-target and theme- "
     "mismatch states, the synthetic instance and `measure --e2e` are "
     "testable on their own (fleet-config#995, #1498, #1507)"),
    ("design_review_walk", "design_review/test_walk.py",
     "design_review's capture probe (NOT_LISTENING vs TIMEOUT) and walk "
     "-- error classification, oversize captures, every walk_context arm "
     "and its golden browser trace -- are testable on their own (fleet- "
     "config#1085, #1244)"),
    ("design_review_web", "design_review/test_web_page.py",
     "design_review's web-page leg -- the section 3 pass rules on known-bad "
     "facts, the search facts against a stubbed preview, preview resolution, "
     "and a whole metrics document scored by design.web.rubric.toml with "
     "Lighthouse and a failed cold load unmeasured, never passed -- is "
     "testable on its own; plus the web-page design standard -- design.web.md "
     "keeps every colour value out of its contract half and front matter, "
     "names every contract token, budgets each page type, and the page rubric "
     "loads through design_review.rubric with every threshold and param token "
     "resolving from the spec; install.ps1 and global-CLAUDE.md reach the file"),
    ("design_review_web_browser", "design_review_web_browser/test_design_review_web_browser.py",
     "the web-page review end to end against a fixture static site through a "
     "sibling venv's Playwright: its own preview started and stopped, and the "
     "152px tablet column, the invisible phone menu and the partial carousel "
     "card each failing their rule while the good page passes; skipped "
     "honestly when no sibling has Playwright"),
    ("design_review_browser", "design_review_browser/test_design_review_browser.py",
     "/design-review's browser leg -- the measure and walk CLIs against the "
     "static fixture pages through a sibling venv's Playwright, skipped honestly "
     "when none has it. ~34 min, so the gate routes it by diff "
     "(`gate_routing.ROUTED_SURFACES`; GATE_FULL=1 forces it) (fleet-config#1481)"),
    ("loopback", "harness/test_loopback.py",
     "the browser suites' loopback helper -- the fixture static handler keeps one client socket across "
     "requests (HTTP/1.1 keep-alive), and a failure carrying ERR_ADDRESS_IN_USE is reported as "
     "PORT POOL EXHAUSTED rather than as a page defect (fleet-config#2096)"),
    ("gate_routing", "e2e/test_gate_routing.py",
     "which diffs run the slow browser suite -- a path matches a routed prefix "
     "exactly or under a directory, an empty or unreadable diff never narrows "
     "past what it can prove, GATE_FULL=1 forces it -- is testable on its own "
     "against a stubbed diff (fleet-config#1481)"),
    ("throwaway_dir", "repo/test_throwaway_dir.py",
     "the design-review suites' temp state dir -- removed when the process "
     "exits on a pass, a failed check and an uncaught exception alike, and "
     "both suites take it from the helper rather than a bare mkdtemp -- is "
     "testable on its own (fleet-config#1484)"),
    ("design_report", "design_checks/test_design_report.py",
     "/design-review's report renderer + mock-up library -- placeholder "
     "filling that never raises, the rubric <-> library agreement in both "
     "directions, every template from the violating fixture, the no-mock-up "
     "note, the fixed section order with the reserved judgment/diff slots, "
     "no screenshot and no external request, render determinism, and the "
     "probe / evaluate --out / render CLI legs -- is testable on its own "
     "(fleet-config#972)"),
    ("design_judgment", "design_checks/test_design_judgment.py",
     "/design-review's bounded judgment stage -- the [[judgment]] checklist "
     "loading + validation, the deterministic judge prompt bounded to the "
     "run's own screenshots and metrics, the partial answer schema "
     "(a malformed answer is dropped and reported, the valid ones kept; a bad "
     "envelope or nothing valid -> unmeasured with every error listed), the "
     "multi-judge merge (agreed answers kept, disagreements not confirmed, "
     "title-matched uncatalogued only), grades untouched by a judgment, and "
     "the judge-prompt / judge-merge / render CLI legs -- is testable on its "
     "own (fleet-config#973)"),
    ("design_ledger", "design_checks/test_design_ledger.py",
     "/design-review's ledger, filing and fleet legs -- the few-KB ledger "
     "entry (ids, statuses, grades, stamps; nothing captured), record / trim "
     "/ previous, the rule-id diff (identical -> all unchanged, one flipped "
     "id -> exactly that id, unmeasured never fixed or regressed, rubric "
     "change noted), the report's diff slot, [[design.accepted]] rule "
     "entries, owner routing (spec/scaffold never on the app), the "
     "issue-body merge (checkbox kept, fixed tag, identical rerun = no "
     "change), the dry-run upsert against a fake gh, the fleet digest "
     "(a rule failing in two apps promoted once, an accepted app excluded) "
     "and the ledger / file / fleet CLI legs on dead-port fixtures -- is "
     "testable on its own, with no real issue touched (fleet-config#974)"),
    ("design_inventory", "design_checks/test_design_inventory.py",
     "/design-review fleet's cross-app inventory comparator -- three "
     "invented fixture apps give exactly the expected INV-01..INV-04 "
     "findings with counts and scopes, byte-identical in any input order; "
     "single-app lines on the app body and cross-app lines on "
     "fleet-config's through filing.py on a dry run; no label, key or "
     "screenshot path in any line; and with no inventory the digest, "
     "bodies and scores unchanged -- is testable on its own, with no real "
     "issue touched (fleet-config#1500); and the inventory sweep -- stable "
     "unclassified ids, reader-answer validation, answers applied in the "
     "comparison, per-app rows with unknown never 0, the repeat check, and "
     "the capture + report legs on fixture runs (fleet-config#1501)"),
    ("rate_gate", "claude_progress/test_rate_gate.py",
     "/audit-fleet's and /cleanup-fleet's proactive session-rate-limit "
     "gate -- OK/PAUSE/UNKNOWN decisions, staleness handling, and the "
     "wait-seconds computation from resets_at -- is testable on its own, "
     "with no real rate-limits.json touched. Replaces the retired "
     "audit_retry dead-man's-switch check. (fleet-config#261)"),
    ("run_window", "claude_progress/test_run_window.py",
     "/cleanup-fleet-all's wall-clock window -- open/closed/unarmed/unknown "
     "decisions against a fixed clock, an unreadable or deadline-less state "
     "never read as open, and an attended arm clearing a stale deadline -- is "
     "testable on its own, with no real clock or state file touched "
     "(fleet-config#2063)"),
    ("send_file", "repo/test_send_file.py",
     "the any-harness `send_file.py` result lines -- SENT only for an accepted "
     "entry, each launcher refusal relayed under its own reason, and "
     "no-session / launcher-down / endpoint-missing / session-host-down / "
     "unreadable-reply each their own UNAVAILABLE -- against a loopback fake "
     "launcher, with no real file sent (fleet-config#1376)"),
    ("instruction_delta", "repo/test_instruction_delta.py",
     "the instruction-line delta a branch reports -- instruction files "
     "only, added and removed lines summed, new untracked files counted, an "
     "unresolvable base reported as a reason rather than +0 -0 -- is testable "
     "on its own, with a throwaway upstream and clone"),
    ("pr_body", "repo/test_pr_body.py",
     "a finish PR body is refused rule by rule -- closing refs that are not "
     "the branch's issue, images, AI attribution or session links, a missing "
     "`Merge danger:` line, a missing or bare `Resting check:` line or `Q4 no` "
     "over a vendored edit, a ticked box with no DONE verdict or FRESH gate "
     "-- passes when clean, and an unreadable PR is NOT CONFIRMED (exit 3), "
     "never a pass"),
    ("resting_check", "resting_check/test_resting_check.py",
     "the resting check's deterministic answers -- a vendored file edited in "
     "place is Q4 yes (uncommitted, committed or new), a dest changed with its "
     "sha is a re-vendor, no manifest is no, a malformed manifest or "
     "unresolvable base is unknown, a doc naming a changed file is a mirror "
     "hint, a new Python or JavaScript function repeating an existing name is "
     "a copy hint -- against throwaway git repos (fleet-config#2419)"),
    ("debug_tags", "repo/test_debug_tags.py",
     "a branch that adds a `[DEBUG-<id>]` tagged line is refused before the "
     "PR, committed, uncommitted or untracked, a clean branch passes, and an "
     "unresolvable base reports not confirmed rather than clean"),
    ("parity", "repo/test_parity.py",
     "/issue-finish's sibling-counterpart report -- an open sibling named, a "
     "link carried only by the sibling found, no link as none, and an "
     "unreadable issue, sibling or timeline as unknown, never done -- with gh "
     "replaced (fleet-config#2411)"),
    ("merge_state_wait", "repo/merge_state/test_merge_wait.py",
     "/issue-finish's wait on a transient merge state -- UNKNOWN polled until it settles, a conflict, closed or "
     "draft PR reported blocked without waiting, a still-transient state at the deadline and an unreadable gh "
     "answer each their own state, never ready -- with gh and the clock replaced (fleet-config#2659)"),
    ("parity_lag", "repo/parity/test_parity_lag.py",
     "the Lite/normal duplicate-PR detector -- the two known same-week pairs found with their merge lag, a "
     "same-files-different-title and a similar-title-different-files near miss left unpaired, an empty week a "
     "real zero, a counterpart named on the PR, its closing issue or a sibling issue covering a one-sided PR, "
     "and a capped or unreadable list unknown, never zero -- with gh replaced (fleet-config#2551)"),
    ("glossary_check", "repo/test_glossary_check.py",
     "an avoided glossary word in a text is flagged with its term in any "
     "casing, from the repo or fleet glossary, and an unreadable text or "
     "glossary is unknown, never clear -- against throwaway folders"),
    ("dirty_tree_check", "repo/test_dirty_tree_check.py",
     "the post-flight dirty-tree decision -- merged-mode expects a "
     "clean default branch, built-mode expects the reported feature "
     "branch with real evidence of work -- is testable on its own, with "
     "a real throwaway git repo (fleet-config#247)"),
    ("dir_holders", "repo/test_dir_holders.py",
     "the repo-agnostic live-holder probe -- path matching, ancestor "
     "exclusion so the probe never reports itself, and a real spawned "
     "holder going LIVE then CLEAR -- is testable on its own, in a repo "
     "with no tests/e2e, no Playwright and no venv (fleet-config#571)"),
    ("worktree_residue", "repo/test_worktree_residue.py",
     "teardown's worktree classifier -- a foreign, clean, squash-merged "
     "worktree defers while the run's own leftover and a dirty or "
     "unmerged foreign one still halt -- is testable on its own against "
     "real throwaway git repos (fleet-config#1077)"),
    ("branch_residue", "repo/test_branch_residue.py",
     "teardown's branch report -- `landed` only on a closed issue plus a "
     "proven-merged tip plus no open PR, `unknown` as its own state, "
     "checked-out/default/no-issue/open-issue never landed, and orphan "
     "`<repo>-wt-*` folders reported without touching them, plus the explicit "
     "`--delete`/`--remote` path (landed-only, re-derived, lease-pinned) -- "
     "is testable "
     "on its own against real throwaway git repos with injected `gh` "
     "lookups (fleet-config#1516, #1528)"),
    ("branch_residue_keep_list", "residue/test_branch_residue_keep_list.py",
     "a landed branch on the owner keep-list is owner-keep and survives `--delete --remote`; an unreadable list deletes nothing, on real git (#2224)"),
    ("branch_residue_contained", "repo/test_branch_residue_contained.py",
     "a no-issue branch lands only when contained in main, else keep or unknown, on real git (#1958)"),
    ("port_sampler", "port_sampler/test_port_sampler.py",
     "the port burst sampler -- TIME_WAIT grouped by the owner remembered "
     "while live, unknown never guessed, 24 h retention, NO_DATA apart from "
     "no burst -- is testable on synthetic rows, with one real loopback "
     "connection proving the table layout (fleet-config#2574)"),
    ("stall_probe", "claude_progress/test_stall_probe.py",
     "the host stall probe -- a late sleep, a slow loopback GET and a slow "
     "per-volume disk read logged as UTC stall records, evidence captured "
     "once per cooldown, one "
     "instance per state dir -- is testable on its own with injected "
     "delays, since a real whole-box stall can't be caused (fleet-config#1106)"),
    ("entry_inventory", "repo/test_entry_inventory.py",
     "the dead-code spike's entry-point inventory and four-state verdict "
     "-- job/launcher/manual/doc/no-launcher entries, import reachability "
     "with tests never roots, dynamic dispatch forced unknown, seasonal "
     "keeps, byte-identical reruns, a clean target tree, and the start "
     "beacon's live/cold/young/inactive reading -- is testable on its own "
     "against a synthetic git repo (fleet-config#961, #1114)"),
    ("start_beacon", "repo/test_start_beacon.py",
     "the interpreter-start beacon -- one ledger record per process even "
     "when site loads a venv twice, the `-m` module name, an unwritable "
     "ledger leaving the host's exit code and output untouched and logged "
     "once, install/uninstall adding and deleting only the .pth -- is "
     "testable on its own with real child interpreters (fleet-config#1114)"),
    ("git_run", "repo/test_git_run.py",
     "the shared `resolve_default_branch_ref` helper -- symbolic-ref "
     "success, candidate probing, terminal fallback, and the "
     "`candidates=()` shape `dirty_tree_check.py` depends on -- is "
     "testable on its own, with a real throwaway git repo (fleet-config#485); "
     "so is `GIT_OPTIONAL_LOCKS=0`, which must be proven against real git "
     "rather than a mock because the change rests entirely on git's own "
     "semantics -- reads take no optional lock, output is unchanged, writes "
     "still take the real one (fleet-config#667)"),
    ("index_lock", "repo/test_index_lock.py",
     "the stranded-`.git/index.lock` detector -- a pure verdict lattice "
     "whose two could-not-establish paths must not collapse into a settled "
     "answer, plus a real reproduction of the 2026-08-01 condition proving "
     "`git status` still exits 0 and reads clean while every write is "
     "frozen -- is testable on its own (fleet-config#667)"),
    ("check_or_write", "repo/test_check_or_write.py",
     "the shared check-or-regenerate tail of the generated-file renderers -- stale to stderr, exit 1 under "
     "`--check`, otherwise rewrite -- is testable on its own, and a structural scan fails on a second "
     "copy of the STALE tail (fleet-config#2000)"),
    ("scoped_discovery", "repo/test_scoped_discovery.py",
     "real scoped links, collisions, worktree sources, and uninstall ownership (fleet-config#748)"),
    ("discovery_probe", "repo/test_discovery_probe.py",
     "native source identity, unstable scope, and failed/unknown instruction evidence stay nonpassing (fleet-config#748)"),
    ("edit_targets", "hooks/test_edit_targets.py",
     "shared native/patch edit targets and multi-file Python syntax feedback (fleet-config#744)"),
    ("agy_guards", "hooks/test_agy_guards.py",
     "the agy plugin's own matchers and hook names refuse the branch-edit, main-commit, AI-trailer, secret and "
     "dated-doc cases through hook_dispatch.py on agy-shaped payloads, and let the clean ones through "
     "(fleet-config#2474)"),
    ("codex_policy_coverage", "harness/test_codex_policy_coverage.py",
     "Codex command/edit policy delivery, multi-target patch behavior, and Claude/Grok compatibility "
     "are exercised through real hook subprocesses (fleet-config#745)"),
    ("payload_normalization", "payload_normalization/test_payload_normalization.py",
     "the Grok camelCase -> Claude snake_case translation every hook "
     "now routes through, and -- the load-bearing half -- that a "
     "Claude-shaped payload is returned as the *identical object*, so a "
     "change that reaches the whole fleet the moment it merges cannot "
     "alter Claude behaviour (fleet-config#491); and Grok's snake_case alias "
     "keys never override its own camelCase values in either key order, so a "
     "session-end Stop stays `StopAtSessionEnd` instead of reaching the chief "
     "inbox as a turn end"),
    ("vendored_drift", "repo/test_vendored_drift.py",
     "the /propagate-vendored [vendored]-manifest drift core -- "
     "manifest parsing, the hash-diff/classify local-drift-vs-behind-HEAD "
     "signals, and an end-to-end scan_fleet against a real throwaway "
     "scaffold + adopter repos -- is testable on its own (fleet-config#338)"),
    ("vendored_wave", "repo/test_vendored_wave.py",
     "/propagate-vendored's per-repo wave plan -- every component a repo is "
     "behind on collapses into one entry with one branch and one PR body "
     "listing each old and new sha, a one-component run keeps its per-"
     "component branch and commit subject, and held components and carriers "
     "are reported instead of targeted -- is testable on its own against a "
     "throwaway scaffold and adopter repos"),
    ("vendored_wave_claim", "repo/test_vendored_wave_claim.py",
     "/propagate-vendored runs one wave at a time -- a second wave is "
     "refused with REFUSED=wave-running while one holds the claim, the "
     "holder may re-acquire and release, a claim past its TTL is reclaimable, "
     "and an unreadable claim reports unknown instead of free"),
    ("vendored_primaries", "repo/test_vendored_primaries.py",
     "landing a fleet primary after a wave and restarting what serves it -- "
     "a repo with a declared restart recipe is landed then restarted, one "
     "without (or the hub and session-host ports) is reported stale and never "
     "restarted, a down or unknown service and a failed restart are their own "
     "states, and the wave report carries one STALE_PRIMARIES= line"),
    ("vendored_ignore", "repo/test_vendored_ignore.py",
     "the generated .ignore block that hides vendored copies from agent "
     "search -- built from the [vendored] dest paths, hand-written lines kept, "
     "a missing/stale/malformed block reported as its own state through the "
     "drift scan and the wave plan, and this repo's own block matching its "
     "own manifest -- is testable on its own against throwaway repos"),
    ("vendored_gate_ledger", "repo/test_vendored_gate_ledger.py",
     "/propagate-vendored's gate-time ledger -- each repo's gate is timed "
     "by the helper that runs it, recorded with its result, and summed into "
     "a run total, and a duration that could not be read (an unspawnable "
     "gate, a planned repo with no record) prints as unknown, never 0 -- is "
     "testable on its own against a throwaway hooks-state dir"),
    ("upstream_sync", "repo/upstream_sync/test_upstream_sync.py",
     "/upstream-sync's watermark only moves over a contiguous run of merged or "
     "skipped source items (a failed middle item holds it), the [upstream] "
     "table round-trips without touching the rest of .fleet.toml, and the "
     "survey, fetch-only remote and licence check work against throwaway "
     "source and local repos"),
    ("downstream_sync", "repo/upstream_sync/test_downstream_sync.py",
     "/downstream-sync's half of the shared [upstream] helper -- an old table "
     "reads and rewrites byte for byte, compare lists local-only work and tells "
     "synced, present and offered commits apart, offer refuses non-candidates, "
     "the spec lint refuses code and private detail, and a returning source item "
     "supersedes the offer -- against throwaway source and local repos"),
    ("watchlist", "audit/test_watchlist.py",
     "the due/fresh/delegated cadence logic and the seed watchlist's "
     "shape are testable on their own (fleet-config#393)"),
    ("fleet10x", "audit/test_fleet10x.py",
     "/fleet-10x's deterministic halves -- active-repo selection, the "
     "recommendation schema, evidence links, impact-over-cost ranking, the "
     "rendered read-only brief and the run footer -- are testable on their "
     "own against fixtures and a throwaway repo (fleet-config#1253)"),
    ("fleet_toml_reader", "repo/test_fleet_toml.py",
     "the one `.fleet.toml` reader: absent / invalid / ok stay distinct states, a non-table is never a "
     "table, and a non-positive-int budget is never accepted (fleet-config#1062)"),
    ("e2e_route", "e2e/test_e2e_route.py",
     "the /e2e skill's deterministic front-end -- classifier/table/"
     "suite/web-surface probing, the byte-verbatim bootstrap with its "
     "refuse-on-divergence contract, and the route fail-safe (no "
     "classifier -> explicit unknown, broken classifier -> full) -- is "
     "testable on its own against synthetic trees (fleet-config#556)"),
    ("mac_premerge_check", "e2e/test_mac_premerge_check.py",
     "/issue-finish's pre-merge Mac check -- adopter and routing conditions, the routed tests passed on, "
     "fail blocking while unknown does not, and no unsettled run reading as a pass -- with routing, ssh "
     "and git injected (fleet-config#2402)"),
    ("load_run_check", "e2e/test_load_run_check.py",
     "/issue-finish's load run -- the background/timing trigger a docs-only diff never matches, the touched "
     "tests it picks (browser tests left out), fail blocking, a timeout unknown, skipped with its reason when another lane is "
     "gating, and unknown never read as a pass -- with diff, lock and runner injected (fleet-config#2412)"),
    ("transcript_capture", "hooks/test_transcript_capture.py",
     "native readers, opt-in routing, session/fork identity and non-destructive rebuilds (#753)"),
    ("conversation_search", "hooks/test_conversation_search.py",
     "the resume-identity + search layer -- capture header round trip, the "
     "content signature surviving a resume, the index.json twin, and FTS "
     "build/query/prune -- runs against synthetic captures in a temp tree "
     "(fleet-config#586)"),
    ("conversation_title", "hooks/test_conversation_title.py",
     "a user title surviving every re-index path (re-digest, a resumed "
     "conversation's re-capture, --force, an index rebuilt from nothing), "
     "clear-falls-back-to-topic, title search incl. title-only changes, and "
     "the writer CLI's call shape and refusals -- invented fixtures in a "
     "temp tree, digest model stubbed (fleet-config#1348)"),
    ("conversation_backfill", "hooks/test_conversation_backfill.py",
     "recovering a stored transcript no live Stop ever captured -- Codex "
     "transcript-inference routing with no marker, session-start filename "
     "stamping instead of datetime.now(), idempotent re-runs, and scoped "
     "discovery across the Claude/Codex transcript stores -- runs against "
     "synthetic transcripts in a temp tree (fleet-config#785)"),
    ("fleet_private_backup", "fleet_private_backup/test_fleet_private_backup.py",
     "the daily backup engine -- three-layer selection over a real git repo, "
     "junction traversal, hardlink dedup proven by st_nlink, retention, the "
     "sample verification, the zero-file regression guard, and three-state "
     "freshness -- needs real temp trees rather than mocks (fleet-config#590)"),
    # test-value-exempt: the only unit that drives scripts/fleet_move/, which nothing else imports
    ("fleet_move", "fleet_move/test_fleet_move.py",
     "the fleet-root move helpers -- a tree walk that records junctions without "
     "entering them, a hardlink-keeping store copy, the [backup] table edit, and the "
     "copy of pre-move Claude history folders (skip, memory clash, MEMORY.md merge, "
     "open-session refusal) -- need real temp trees, junctions and hardlinks "
     "(fleet-config#2166, #2181)"),
    ("wait_for_sentinel", "claude_progress/test_wait_for_sentinel.py",
     "/audit-fleet step 2's foreground blocking wait -- injected-clock pure "
     "logic, the real CLI's exit-0-only-if-found / exit-2-if-not contract, "
     "and the SKILL.md wiring that routes the orchestrator through it instead "
     "of a model-composed Monitor loop -- is testable on its own "
     "(fleet-config#609, reopened)"),
    ("acceptance_audit", "audit/test_acceptance_audit.py",
     "/issue-finish's per-criterion acceptance tally -- checkbox parsing, a "
     "missing verdict as incomplete, every state, and the unattended rule -- "
     "is testable on its own with gh stubbed out (fleet-config#958)"),
    ("gate_evidence", "e2e/test_gate_evidence.py",
     "FRESH/STALE/MISSING/UNKNOWN gate evidence bound to a working-tree hash "
     "-- tracked edits, untracked files, identical commits, mid-run changes, "
     "a linked worktree and the untouched real index -- against temp repos "
     "(fleet-config#957)"),
    ("unit_history", "unit_history/test_unit_history.py",
     "the acceptance gate's per-unit run history -- ledger rows with tree hash and run id, the spawn probe "
     "counting a real child and staying inert without its env var, its coverage half recording lines per "
     "unit, unit selection, unit outcomes and medians -- against a "
     "temp state dir and repo (fleet-config#2120)"),
    ("weekly_burst", "weekly_burst/test_burst.py",
     "the weekly burst's verdicts -- a red unit exits 1 and is named, the hermetic legs run in a detached clone "
     "without the working tree's ignored files, and a skipped leg, an unmakeable clone, missing gate history or "
     "a green exit with no ledger row is not-confirmed (exit 3) -- against throwaway repos and a temp state dir "
     "(fleet-config#2120)"),
    ("weekly_burst_bounds", "weekly_burst/test_burst_bounds.py",
     "the weekly burst's bounds -- a leg past its ceiling has its whole process tree ended and is "
     "not-confirmed (exit 3) with a heartbeat while it runs, no coverage map comes from a cut-short gate, and "
     "a run ended mid-leg leaves its summary with that leg not-confirmed -- against a throwaway repo "
     "(fleet-config#2577)"),
    ("test_value_ratchet", "test_value/test_test_value_ratchet.py",
     "the test-value ratchet's four rules -- spawn-budget, flake-ledger, new-test-value against the merge "
     "base's baseline and the weekly coverage map, hermetic -- each failing without its rule, and a missing "
     "report, ledger or map as exit 3 -- against a throwaway repo and fake ledgers (fleet-config#2120)"),
    ("clone_baseline", "test_value/test_clone_baseline.py",
     "spawn baselines measured in a fresh clone -- a unit that spawns more in a clone than its entry fails the "
     "refresh and the gate naming both counts, matching or lower clone counts pass, a baseline change no clone "
     "measured fails, and no merge base is not confirmed -- against a throwaway repo whose fake gate's count "
     "depends on a gitignored file (fleet-config#2323)"),
    ("clone_baseline_skipped", "test_value/test_clone_baseline_skipped.py",
     "a suite the fresh clone skips keeps its spawn entry, and only --allow-additions raises "
     "it to the count it ran at here -- against a throwaway repo whose fake gate skips (fleet-config#2443)"),
    ("issue_state_gate", "repo/test_issue_state_gate.py",
     "/cleanup-fleet's and /cleanup-fleet-all's pre-dispatch state re-check "
     "-- gh-outcome classification into open/closed/unknown, and the "
     "partition proving a closed issue never reaches the dispatch bucket -- "
     "is testable on its own, with gh monkeypatched out (fleet-config#623)"),
    ("gh_issue_fetch", "repo/test_gh_issue_fetch.py",
     "the direct-Issues-API fetch that replaces `gh search issues --owner` "
     "as the primary working-set source -- per-repo aggregation and the "
     "degrade-don't-block path when one repo's fetch fails -- is testable "
     "on its own, with gh monkeypatched out (fleet-config#623)"),
    ("owner_check", "owner_check/test_owner_check.py",
     "the owner-check rule (title-only words, diff paths, in-session "
     "verification, an explicit none never suppressing a hit), the comment "
     "block round-trip, the back-fill list parser and every CLI leg -- "
     "finish/gate/clear/mark/list with unknown as its own exit code -- are "
     "testable on their own, with gh replaced by a fake"),
    ("agy_rules", "agy_rules/test_agy_rules.py",
     "global-CLAUDE.md splits at a `##` heading into the two agy global-rules files without losing a byte, each part "
     "under the size guard that sits below agy's per-file cut, the end of the file landing in the second part; sync, "
     "check and remove replace an empty file, never write through a link or over foreign content, and treat CRLF as "
     "no drift -- against a temp home, never the real one (fleet-config#2471)"),
    ("proposal_report", "proposal_report/test_proposal_report.py",
     "the proposal report's quadrant placement, the page's chart dots and filter attributes matching the "
     "list, escaping, and the Board-ask helper's dry run, posting, link and no-repeat rule -- against a "
     "temp plan file and ledger, never the live Board (fleet-config#2261)"),
    ("fleet_password", "fleet_password/test_fleet_password.py",
     "the one-password fleet script finds the vendored-password apps, sets each "
     "through its own setter on stdin, checks it back, backs up and restores the "
     "old hash, refuses empty or mismatched entries and never echoes the "
     "password -- against temp fixture apps only (fleet-config#2064)"),
    ("workflow_capabilities", "audit/test_workflow_capabilities.py",
     "interactive cleanup request/result gates and portable skill contracts (#749)"),
    ("quota_snapshots", "claude_progress/test_quota_snapshots.py",
     "native source validation, account scope, freshness and atomic concurrent producer writes (#751)"),
    ("grok_statusline", "statusline/test_grok_statusline.py",
     "the Grok status row labels Claude's limits as Claude's, never shows a Grok limit or a zero for "
     "an unknown, and the opt-in config merge only adds a row where none is set"),
    ("agy_statusline", "statusline/test_agy_statusline.py",
     "the agy status row omits an unknown context instead of showing zero, its session-context snapshot is the "
     "shape lane_compact reads, keyed by the conversation id, and the opt-in config merge only adds a row where none is set"),
    ("codex_model_policy", "harness/test_codex_model_policy.py",
     "the opt-in Codex model-policy merger preserves unrelated settings, validates the generated four-model catalog, "
     "and leaves config untouched on a failed native preflight (#793); the opt-in Codex footer merger preserves "
     "custom settings/comments, appends native quota items, and stays idempotent against synthetic config files "
     "(#752); the opt-in Claude/Codex retention merger preserves unrelated settings, pins a ten-year floor, "
     "removes truncation controls, and remains idempotent (#797)"),
    ("codex_refusal_probe", "harness/test_codex_refusal_probe.py",
     "the live Codex refusal probe reports a workspace Codex left untrusted as unknown naming the missing "
     "trust, with a stand-in codex binary, never as pass or fail"),
    ("hook_dispatch", "hooks/test_hook_dispatch.py",
     "the one-process dispatcher's failure paths -- a crash, a raw "
     "sys.exit(2), stray stdout, a swallowed verdict -- need throwaway hook "
     "modules no real hook resembles (#1274)"),
    ("bash_windows_path_guard", "hooks/test_bash_windows_path_guard.py",
     "the guard's root-cause attribution -- a trailing backslash immediately "
     "before a closing double-quote escapes it instead of closing the "
     "string -- is pinned against the exact command that misattributed the "
     "break to the wrong path (#800)"),
    ("static_ratchet_gate", "repo/test_static_ratchet_gate.py",
     "the ratchet stage's exit-code mapping -- 3 (a detector could not run) "
     "fails as NOT CONFIRMED instead of landing in SKIP the way "
     "`shared.SKIP_EXIT` would read it -- and the acceptance criteria on a "
     "throwaway tree with the real ruff and jscpd: baselined hits pass, a new "
     "unused import or duplicate block fails by name, a missing prerequisite "
     "is a hard failure (fleet-config#1514)"),
    ("docs_ratchet_gate", "repo/test_docs_ratchet_gate.py",
     "the docs ratchet stage's exit-code mapping -- 3 (could not count) fails "
     "as NOT CONFIRMED instead of landing in SKIP the way `shared.SKIP_EXIT` "
     "would read it -- and the acceptance criteria on a throwaway git tree: a "
     "baselined marker passes, an added issue reference or changelog heading "
     "fails by name, an unclosed fence is exit 3 (fleet-config#1542)"),
    ("structure_ratchet_gate", "acceptance/test_structure_ratchet_gate.py",
     "the structure ratchet stage's exit-code mapping -- 3 (could not "
     "measure) fails as NOT CONFIRMED instead of landing in SKIP the way "
     "`shared.SKIP_EXIT` would read it -- and the acceptance criteria on a "
     "throwaway git tree: a line appended to a baselined file or a new "
     "101-line function fails with the teaching message and reverting "
     "passes, an unparseable Python file is exit 3 (fleet-config#1549)"),
    ("comment_ratchet_gate", "acceptance/test_comment_ratchet_gate.py",
     "the comment ratchet stage's exit-code mapping -- 3 (could not scan) "
     "fails as NOT CONFIRMED instead of landing in SKIP the way "
     "`shared.SKIP_EXIT` would read it -- and the acceptance criteria on a "
     "throwaway git tree: a new issue reference in a comment fails by name "
     "and reverting passes, one inside a string does not count, a Python "
     "file that does not tokenize is exit 3"),
    ("instruction_ratchet_gate", "acceptance/test_instruction_ratchet_gate.py",
     "the instruction ratchet stage's exit-code mapping -- 3 (could not "
     "measure) fails as NOT CONFIRMED instead of landing in SKIP the way "
     "`shared.SKIP_EXIT` would read it -- and the acceptance criteria on a "
     "throwaway git tree: a new rule hit in CLAUDE.md fails naming the file "
     "and the rule and reverting passes, one inside a code fence does not "
     "count, an unclosed fence is exit 3"),
    ("doc_refs_ratchet_gate", "acceptance/test_doc_refs_ratchet_gate.py",
     "the doc references ratchet stage's exit-code mapping -- 3 (could not "
     "resolve) fails as NOT CONFIRMED instead of landing in SKIP the way "
     "`shared.SKIP_EXIT` would read it -- and the acceptance criteria on a "
     "throwaway git tree: a new reference to a missing path in a doc fails "
     "naming the doc and the path and reverting passes, one inside a code "
     "fence does not count, an unclosed fence is exit 3"),
    ("request_budget_ratchet_gate", "acceptance/request_budget/test_request_budget_ratchet_gate.py",
     "the request-budget ratchet stage's exit-code mapping -- 3 (could not "
     "read through) fails as NOT CONFIRMED instead of landing in SKIP the way "
     "`shared.SKIP_EXIT` would read it -- and the acceptance criteria on a "
     "throwaway git tree: a new short-sleep loop fails naming the file and the "
     "rule and reverting passes, a declared loop does not count, an unparseable "
     "tracked file is exit 3"),
    ("dead_code_ratchet_gate", "acceptance/test_dead_code_ratchet_gate.py",
     "the dead-code ratchet stage's exit-code mapping -- 3 (could not "
     "resolve) fails as NOT CONFIRMED instead of landing in SKIP the way "
     "`shared.SKIP_EXIT` would read it -- and the acceptance criteria on a "
     "throwaway git tree: a new uncalled function fails naming the file and "
     "the function and reverting passes, a called one does not count, an "
     "unparseable tracked file is exit 3"),
    ("conventions_ratchet_gate", "acceptance/test_conventions_ratchet_gate.py",
     "the conventions ratchet stage's exit-code mapping -- 3 (could not "
     "scan) fails as NOT CONFIRMED instead of landing in SKIP the way "
     "`shared.SKIP_EXIT` would read it -- and the acceptance criteria on a "
     "throwaway git tree: a new spawn without creationflags, `print` in "
     "library code, drive-path literal or raw git spawn fails naming the "
     "file and the rule and reverting passes, an unparseable tracked file "
     "is exit 3"),
    ("runtime_write_ratchet_gate", "acceptance/runtime_write/test_runtime_write_ratchet_gate.py",
     "the runtime write ratchet stage's exit-code mapping for the static "
     "check, the snapshot and the probe -- 3 (could not establish) fails as "
     "NOT CONFIRMED instead of landing in SKIP the way `shared.SKIP_EXIT` "
     "would read it -- and the acceptance criteria on a throwaway git tree: "
     "a new write resolving under a code folder fails naming the file and "
     "reverting passes, a file the run left under a code folder fails the "
     "probe, a probe without its snapshot is exit 3"),
    ("skip_delta", "chief_ops/test_skip_delta.py",
     "the merge-verification skip-delta report -- pytest summary/`-rs`/`-v` "
     "parsing, the count fact and the set fact carrying separate unknowns, "
     "and the 17->19 app-launcher fresh-checkout round pinned as the anchor "
     "case -- is testable on its own against recorded output (#846)"),
    ("grok_assistant", "chief_ops/test_grok_assistant.py",
     "the Grok chief assistant's boundary -- the --deny rules checked with "
     "Grok's documented prefix/glob matching (every chief_ops write verb, gh "
     "write, interpreter and shell wrapper denied, every brief command still "
     "allowed), the PreToolUse guard's closed list, and the owner-only "
     "Telegram poller against a fake transport, with no grok run, network "
     "or token"),
    ("grokbot_status", "grokbot/test_status.py",
     "the Grok Bot desktop-app check -- every state read from a fake process "
     "table and status file (a reused pid or a half-started app is never up, "
     "unknown is never counted as up), `ensure` starting only a down app, "
     "refusing on unknown, and the one-ping-per-outage episode, with the "
     "launcher and notifier faked and subprocess replaced so no real app "
     "start or message can happen"),
    ("grokbot_attention", "grokbot/test_attention.py",
     "the read-only Grok Bot attention digest over faked sources -- none "
     "versus items, an unreadable source printing UNKNOWN with exit 3 and "
     "never folding into none, channel sessions skipped, GET-only board "
     "reads, and a scan proving the verb has no write path"),
    ("grokbot_switch", "grokbot/test_switch.py",
     "the app-launcher Grok Bot switch reader and its consumers -- on, off, "
     "missing field, non-boolean value and an unreachable endpoint each "
     "mapping to on/off/unknown (never on), `ensure` doing nothing and exiting "
     "0 when off or unknown, the digest line reading disabled/unknown, and the "
     "attention digest quiet when off, over a fake launcher response with the "
     "live switch never read"),
    ("grokbot_relay", "grokbot/test_relay.py",
     "the Grok Bot relay against a loopback fake launcher that records every "
     "POST -- the sender tag, delivery to the chief and channel sessions, "
     "refusal of credentials, destructive steers, dead/external/ambiguous "
     "targets and an unwritable or in-tree log (each with nothing sent), "
     "redacted reads, and a call log with no bodies or ids, with no write in "
     "the code tree"),
    ("readme_fence_refs", "acceptance/readme_fence/test_readme_fence_refs.py",
     "the fenced-block half of the docs-history check the vendored scripts/docs_ratchet.py "
     "skips -- README.md's `## Layout` tree can gather an issue reference or provenance aside "
     "unnoticed -- tested on a synthetic fence and the live README (fleet-config#1697)"),
) + SPLIT_UNIT_CHECKS
