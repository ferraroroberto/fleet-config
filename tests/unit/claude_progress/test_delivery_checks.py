"""claude_progress delivery judgement: a self-reported zero-work run, the checked-in scheduled wrappers, the captured end-to-end run, --delivery-check and a run that invoked nothing.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/claude_progress/test_delivery_checks.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

from _suite import INIT_LINE, ROOT, TOOL_LINE, _h, check, cp, zero_work_script  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402


def report_script(report: str, before: str = "") -> str:
    """A child that starts, runs `before`, then delivers `report` as both assistant text and the
    result event, and exits 0."""
    return ("import json,sys; " + INIT_LINE + before + f"report = {report!r}; "
            "print(json.dumps({'type':'assistant','message':{'content':[{'type':'text','text':report}]}}), flush=True); "
            "print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':report}), flush=True); "
            "sys.exit(0)")


def run_script(script: str) -> tuple:
    """`script` as the adapter's child: its exit code, the formatter and the milestones."""
    lines: list[str] = []
    formatter = cp.ProgressFormatter(emit=lines.append)
    code = cp.run_process([sys.executable, "-c", script], formatter=formatter)
    return code, formatter, "\n".join(lines)


def judged(result: str) -> tuple:
    """A formatter that saw one successful `result` event of a run taken as completed, with its milestones."""
    lines: list[str] = []
    formatter = cp.ProgressFormatter(emit=lines.append, clock=lambda: 0.0)
    formatter.handle_event({"type": "result", "subtype": "success", "is_error": False, "result": result})
    formatter.finish(cp.RunOutcome(cp.RunState.COMPLETED, 0))
    return formatter, "\n".join(lines)


# ---- self-reported zero-work run: ends normally, delivers nothing (fleet-config#519) ----

zero_exit, zero_formatter, zero_output = run_script(zero_work_script)
check(zero_exit == cp.SELF_REPORTED_FAILURE_EXIT_CODE,
      "a self-reported zero-work run exits non-zero even though the child exited 0")
check(zero_formatter.saw_self_reported_failure,
      "the formatter records that the run reported its own delivery assertion failed")
check("❌ failed" in zero_output and "delivered no work" in zero_output,
      "the terminal milestone names the zero-work cause distinctly")
check("✅ completed" not in zero_output, "a zero-work run is never reported as completed")

# The final report arrives twice (assistant text, then the result event); the
# marker must register on the first copy, before dedup drops the second.
dup_report = "Final report\nSCHEDULED-RUN-FAILED — digest comment never attempted"
dup_lines: list[str] = []
dup_formatter = cp.ProgressFormatter(emit=dup_lines.append, clock=lambda: 0.0)
dup_formatter.handle_event(
    {"type": "assistant", "message": {"content": [{"type": "text", "text": dup_report}]}}
)
dup_formatter.handle_event(
    {"type": "result", "subtype": "success", "is_error": False, "result": dup_report}
)
dup_formatter.finish(cp.decide(dup_formatter.evidence(child_exit=0)))
dup_output = "\n".join(dup_lines)
check(dup_formatter.saw_self_reported_failure,
      "the marker registers even when the duplicate copy is deduped away")
check(dup_output.count("digest comment never attempted") == 1,
      "the deduped second copy of the report is still not re-emitted")

# A run that delivered must stay green — the marker is opt-in, not a default.
delivered_formatter, delivered_output = judged(
    "Fleet audit — 0 to audit, 31 unchanged; digest posted, Telegram pinged.")
check(not delivered_formatter.saw_self_reported_failure and "✅ completed" in delivered_output,
      "an all-unchanged run that still delivered a digest stays a success")

# The marker is line-anchored: a successful run that quotes its own rulebook
# ("...prints SCHEDULED-RUN-FAILED when the assertion fails") is not turned red.
check(not cp._is_self_reported_failure(
          "Delivered. The rule says to print SCHEDULED-RUN-FAILED when nothing shipped."),
      "a mid-sentence mention of the marker does not trip the detector")
for shape in (
    "SCHEDULED-RUN-FAILED - no repo evaluated",
    "report\n  SCHEDULED-RUN-FAILED - no digest",
    "report\n- SCHEDULED-RUN-FAILED - no digest",
    "report\n> SCHEDULED-RUN-FAILED - no digest",
):
    check(cp._is_self_reported_failure(shape),
          f"the marker is detected at the start of a line: {shape.splitlines()[-1].strip()[:34]!r}")

# ---- the marker in a run's own report: which reports fail a child that exits 0 ----

# Kept ASCII where they cross the Windows argv boundary, like `ZERO_REPORT`.
SKIP_REPORT = "Cleanup-fleet-all SKIPPED (session limit)\nSCHEDULED-RUN-SKIPPED - session limit: reset out of reach"
# Shaped like step 10's halted-run template: a halted run must not show green on the Jobs card.
HALTED_REPORT = (
    "Cleanup-fleet-all HALTED at local-llm-hub#451 - see below\n"
    "  ...\n"
    "  RESIDUE (run halted): local-llm-hub - "
    "E:\\sample\\local-llm-hub-wt-451 would not delete\n"
    "     Not started because of the halt: 4 issue(s) in maintainability\n\n"
    "SCHEDULED-RUN-FAILED - halted at local-llm-hub#451: "
    "would not delete, 4 issue(s) never started"
)
# A run that found candidates and skipped every one of their repos processed nothing.
ALL_SKIPPED_REPORT = (
    "Cleanup-fleet-all complete\n"
    "  candidates: 11 dispatched, 0 already-closed, 0 unresolved\n"
    "  skipped: 4 repos, 11 issues unprocessed (1 repo state unknown) - 0 recovered on retry\n"
    "  deferred repos (skipped at pre-flight, re-checked after the last bucket):\n"
    "    website - dirty (working tree not clean) - 7 issue(s) unprocessed\n\n"
    "SCHEDULED-RUN-FAILED - every candidate repo was skipped "
    "(4 repos, 11 issues unprocessed), no lane ran"
)
# The stream also carries the invoked SKILL.md as "user"-kind text (not a tool_result), and that
# text holds a worked example of the marker at column 0, which must never be scored.
SKILL_PREAMBLE = (
    "**If (and only if) step 7's workflow result carries a non-null "
    "`halted`**, also print the literal line, exactly as shown above:\n\n"
    "SCHEDULED-RUN-FAILED — halted at local-llm-hub#N: "
    "E:\\sample\\local-llm-hub-wt-451 would not delete, "
    "4 issue(s) never started\n\n"
    "Next: escalated issues need a human."
)
preamble_event_line = (
    "print(json.dumps({'type':'user','message':{'content':"
    f"[{{'type':'text','text':{SKILL_PREAMBLE!r}}}]}}}}), flush=True); "
)
FAILED = cp.SELF_REPORTED_FAILURE_EXIT_CODE
# (report, what the child prints before it, expected exit, what the case shows)
REPORT_CASES = (
    (SKIP_REPORT, TOOL_LINE, 0, "a run that prints SCHEDULED-RUN-SKIPPED exits 0, so no job-failed event is raised"),
    (HALTED_REPORT, "", FAILED, "a cleanup-fleet-all halted-run report fails even though the child exited 0"),
    (ALL_SKIPPED_REPORT, "", FAILED, "an all-candidate-repos-skipped report fails even though the child exited 0"),
    ("Cleanup-fleet-all complete\n  documentation: 3 merged, 1 escalated", preamble_event_line + TOOL_LINE, 0,
     "the SKILL.md preamble's column-0 marker example does not fail a delivered run"),
    ("Cleanup-fleet-all HALTED at local-llm-hub#451\n"
     "SCHEDULED-RUN-FAILED — halted at local-llm-hub#451: would not delete, 4 issue(s) never started",
     preamble_event_line + TOOL_LINE, FAILED,
     "a genuine marker in the run's own final report still fails, right after the same ignored preamble"),
)
for report, before, expected_exit, what in REPORT_CASES:
    code, formatter, _ = run_script(report_script(report, before))
    check(code == expected_exit and formatter.saw_self_reported_failure == (expected_exit == FAILED), what)
check(not cp._is_self_reported_failure(SKIP_REPORT), "SCHEDULED-RUN-SKIPPED is not read as a self-reported failure")

# The other side of the rule: skipping *some* repos, or none, is normal operation.
for report, what in (
    ("Cleanup-fleet-all complete\n  documentation: 3 merged, 1 escalated\n"
     "  skipped: 0 repos, 0 issues unprocessed (0 repo state unknown)\n",
     "a cleanup-fleet-all run that completed all lanes stays a success"),
    ("Cleanup-fleet-all complete\n  skipped: 1 repos, 2 issues unprocessed (0 repo state unknown) - "
     "1 recovered on retry\n  documentation: 3 merged, 0 escalated\n",
     "a run that skipped some repos but shipped lanes stays a success"),
):
    check(not judged(report)[0].saw_self_reported_failure, what)

# The marker is a contract between this adapter and the skills that print it.
audit_skill = (ROOT / ".claude" / "skills" / "audit-fleet" / "SKILL.md").read_text(encoding="utf-8")
check(cp.SELF_REPORTED_FAILURE_MARKER in audit_skill,
      "audit-fleet's SKILL.md prints the exact marker string the adapter detects")
cleanup_all_skill = (ROOT / ".claude" / "skills" / "cleanup-fleet-all" / "SKILL.md").read_text(encoding="utf-8")
check(cp.SELF_REPORTED_FAILURE_MARKER in cleanup_all_skill,
      "cleanup-fleet-all's SKILL.md prints the exact marker string the adapter detects")
check("rate_gate.py check --pause-cycles 3" in cleanup_all_skill
      and "CLEARS_WITHIN_BUDGET=no" in cleanup_all_skill and "SCHEDULED-RUN-SKIPPED" in cleanup_all_skill,
      "cleanup-fleet-all's SKILL.md asks the gate whether a pause can clear and prints the skip marker when not")


# ---- all checked-in scheduled wrappers use the one shared adapter ----

wrapper_expectations = {
    "audit-fleet": ('"/audit-fleet %~1"', "--model claude-sonnet-5-6", "--effort high"),
    "cleanup-fleet-all": ('"/cleanup-fleet-all %~1"', "--model claude-sonnet-5-6", "--effort high"),
    "config-map": ('"/config-map"',),
    "context-audit": ('"/context-audit"',),
    "context-purge": ('"/context-purge fleet"', "--model opus"),
    "fleet-health": ('"/fleet-health"',),
    "insights-weekly": ('"/insights-weekly"',),
    "inspiration-scan": ('"/inspiration-scan"',),
    "learning-log": ('"/learning-log"', "--model claude-sonnet-5-6", "--effort high"),
    "memory-review": ('"/memory-review %~1"',),
    "perf-sweep": ('"/perf-sweep %~1"', "--model claude-sonnet-5-6", "--effort high"),
    "prompt-audit": ('"/prompt-audit %~1"', "--delivery-check"),
    "retro-fleet": ('"/retro-fleet"', "--model claude-sonnet-5-6", "--effort high"),
    "sota-watch": ('"/sota-watch"',),
    "system-map": ('"/system-map"',),
}

# A wrapper that needs no agent session calls its own script directly: there is no stream, tool
# work or delivery for the adapter to judge, and the script's exit code is the verdict.
direct_wrappers = {"weekly-burst": "burst.py", "handover-distill": "distill.py"}

# A slot claim — a weekday, a clock time, or "overnight" — restates live
# app-launcher Jobs config, which moves on every Jobs-UI edit while the comment
# stays put; three wrappers were outright fiction by the time it was noticed
# (fleet-config#520). The registry owns the schedule; a wrapper points at it.
_DAY_NAMES = (
    "mon|monday|tue|tues|tuesday|wed|weds|wednesday|thu|thur|thurs|thursday"
    "|fri|friday|sat|saturday|sun|sunday"
)
slot_claim = re.compile(
    rf"\b(?:{_DAY_NAMES})s?\b|\b\d{{1,2}}:\d{{2}}\b|\bovernight\b",
    re.IGNORECASE,
)

wrappers = sorted((ROOT / ".claude" / "skills").glob("*/run-weekly.bat"))
check(len(wrappers) == len(wrapper_expectations) + len(direct_wrappers) == 17,
      "the wiring test covers all seventeen scheduled wrappers")
for wrapper in wrappers:
    text = wrapper.read_text(encoding="utf-8")
    if wrapper.parent.name in direct_wrappers:
        script = direct_wrappers[wrapper.parent.name]
        check(script in text and "claude_progress" not in text and "claude -p" not in text.lower(),
              f"{wrapper.parent.name}: runs {script} directly, with no agent session")
        check(slot_claim.search(text) is None, f"{wrapper.parent.name}: states no schedule slot")
        continue
    expected = wrapper_expectations.get(wrapper.parent.name, ())
    check("claude_progress.py" in text and "claude -p" not in text.lower(),
          f"{wrapper.parent.name}: uses the shared adapter, not direct claude -p")
    check("--permission-mode bypassPermissions" in text,
          f"{wrapper.parent.name}: preserves unattended permission mode")
    check(all(fragment in text for fragment in expected),
          f"{wrapper.parent.name}: preserves prompt/model/effort arguments")
    slot = slot_claim.search(text)
    found = slot.group(0) if slot else ""
    check(slot is None,
          f"{wrapper.parent.name}: states no schedule slot (found {found!r})")



# ---- the captured 2026-08-06 run, end to end (#560) ----
#
# tests/fixtures/audit_fleet_20260806_false_success.log is the real adapter
# output from job codebase-audit-fleet run 20260806T110001, kept verbatim: it
# diagnosed the truncation in one line and declared success on the next, and
# the job recorded exit 0 while auditing zero repos. Replaying a child with the
# same shape must now flip the verdict.

_fixture = (ROOT / "tests" / "fixtures" / "audit_fleet_20260806_false_success.log").read_text(
    encoding="utf-8")
check("burst of 5 unknown stream record(s) near shutdown" in _fixture,
      "fixture: the captured run really did detect a truncated stream")
check("✅ completed · exit 0" in _fixture,
      "fixture: and reported it as a completed run on the very next line")

# 19 unknown records then a clean exit 0 — the captured run's shape, with no
# kill signature anywhere, because #519 disabled the kill that used to print it.
_replay_script = (
    "import json,sys; "
    "print(json.dumps({'type':'system','subtype':'init','claude_code_version':'test',"
    "'model':'fixture'}), flush=True); "
    "[print(json.dumps({'type':'future_event','n':i}), flush=True) for i in range(19)]; "
    "sys.exit(0)"
)
_replay_lines: list[str] = []
_replay_formatter = cp.ProgressFormatter(emit=_replay_lines.append)
_replay_exit = cp.run_process([sys.executable, "-c", _replay_script], formatter=_replay_formatter)
_replay_output = "\n".join(_replay_lines)
check(_replay_exit == cp.TRUNCATED_STREAM_EXIT_CODE,
      "replaying the captured run's shape exits non-zero with the truncated-stream code")
check("✅ completed · exit 0" not in _replay_output,
      "replaying the captured run no longer yields the false success it recorded")
check("❓ not confirmed" in _replay_output,
      "replaying the captured run reports delivery as unconfirmed")
check(not _replay_formatter.saw_kill_signature,
      "and it gets there with no kill signature at all — the signal #519 disabled")


# ---- --delivery-check: an outer post-condition on the fact (#560) ----
#
# Every other detector here pattern-matches a *symptom* of a run that delivered
# nothing, and each has been its own incident. This one asks the question that
# actually matters, from outside the child, whatever the child's exit code was.

_dc_flag, _dc_value = cp.DELIVERY_CHECK_FLAG, "E:/check.py"
for form in ([_dc_flag, _dc_value], [f"{_dc_flag}={_dc_value}"]):
    _rem, _stall, _delivery = cp.parse_adapter_flags(["/audit-fleet", *form, "--model", "opus"])
    check(_rem == ["/audit-fleet", "--model", "opus"],
          f"parse_adapter_flags strips {form[0]} — claude would reject it as unknown")
    check(_delivery == _dc_value, f"parse_adapter_flags reads the script path from {form[0]}")

_rem, _stall, _delivery = cp.parse_adapter_flags(
    ["/x", "--stall-timeout", "900", _dc_flag, _dc_value])
check(_rem == ["/x"] and _stall == 900.0 and _delivery == _dc_value,
      "both adapter flags can be given together")
try:
    cp.parse_adapter_flags(["/x", _dc_flag])
    _rejected = False
except ValueError:
    _rejected = True
check(_rejected, "a --delivery-check with no value is a usage error, not a silent skip")

_dc_tmp = Path(tempfile.mkdtemp(prefix="claude_progress_delivery_"))
try:
    _ok = _dc_tmp / "ok.py"
    _ok.write_text("print('digest comment posted 2026-08-06')\n", encoding="utf-8")
    _bad = _dc_tmp / "bad.py"
    _bad.write_text("import sys\nprint('no digest comment for today')\nsys.exit(1)\n", encoding="utf-8")

    _lines: list[str] = []
    check(cp.run_delivery_check(str(_ok), cp.ProgressFormatter(emit=_lines.append)) is True,
          "run_delivery_check: an exit-0 post-condition confirms delivery")
    check(any("delivery confirmed" in line for line in _lines),
          "run_delivery_check: a confirmed delivery says so in the log")

    _lines = []
    check(cp.run_delivery_check(str(_bad), cp.ProgressFormatter(emit=_lines.append)) is False,
          "run_delivery_check: a non-zero post-condition means delivery is NOT confirmed")
    check(any("NOT confirmed" in line and "no digest comment" in line for line in _lines),
          "run_delivery_check: the check's own output is quoted so a human knows what failed")

    _lines = []
    check(cp.run_delivery_check(str(_dc_tmp / "missing.py"),
                                cp.ProgressFormatter(emit=_lines.append)) is False,
          "run_delivery_check: a check that cannot run is unconfirmed, never confirmed")
finally:
    remove_dir(_dc_tmp)

# ---- a run that invoked nothing is not a success (fleet-config#689) ----

# The exact 2026-08-20 shape: session starts, model answers in prose, stream
# completes, child exits 0 -- and not one tool was ever invoked. None of the
# four detectors above can see it: nothing was killed, nothing stalled, the
# stream was whole, and a skill that never started printed no failure marker.
IDLE_REPLY = "Ready — what would you like to do?"
idle_exit, idle_formatter, idle_output = run_script(report_script(IDLE_REPLY))
check(idle_exit == cp.NO_TOOL_USE_EXIT_CODE,
      "a run that invoked no tools exits non-zero even though the child exited 0")
check(not idle_formatter.saw_tool_use,
      "the formatter records that nothing was ever invoked")
check("invoked no tools" in idle_output,
      "the terminal milestone names the no-tool cause distinctly")
check("✅ completed" not in idle_output,
      "a run that invoked nothing is never reported as completed")
check(idle_exit not in {
          cp.STALL_EXIT_CODE,
          cp.BACKGROUND_KILL_EXIT_CODE,
          cp.SELF_REPORTED_FAILURE_EXIT_CODE,
          cp.TRUNCATED_STREAM_EXIT_CODE,
          cp.DELIVERY_NOT_CONFIRMED_EXIT_CODE,
      },
      "the no-tool exit code stays distinct from all five codes already in use")

# A sub-agent or workflow is a tool invocation too, and arrives on the system
# channel rather than as an assistant `tool_use` block. An orchestrator that
# only dispatches agents must not read as having done nothing.
task_script = (
    "import json,sys; "
    + INIT_LINE
    + "print(json.dumps({'type':'system','subtype':'task_started',"
    "'task_id':'child-1','description':'fan out'}), flush=True); "
    "sys.exit(0)"
)
task_formatter = cp.ProgressFormatter(emit=lambda *_: None)
task_exit = cp.run_process([sys.executable, "-c", task_script], formatter=task_formatter)
check(task_exit == cp.INCOMPLETE_WORK_EXIT_CODE and task_formatter.saw_tool_use,
      "a dispatched task counts as work but must finish before success (#750)")

# A child that failed on its own keeps its own verdict -- the no-tool wording
# must not overwrite a cause the child already named.
own_failure_lines: list[str] = []
own_failure_exit = cp.run_process(
    [sys.executable, "-c", "import json,sys; " + INIT_LINE + "sys.exit(7)"],
    formatter=cp.ProgressFormatter(emit=own_failure_lines.append),
)
check(own_failure_exit == 7 and "invoked no tools" not in "\n".join(own_failure_lines),
      "a child that exited non-zero keeps its own exit code and wording")


# The launcher wires it up, or the whole mechanism is theoretical.
_audit_bat = ROOT / ".claude" / "skills" / "audit-fleet" / "run-weekly.bat"
_bat_text = _audit_bat.read_text(encoding="utf-8")
check(cp.DELIVERY_CHECK_FLAG in _bat_text,
      "audit-fleet's launcher passes a delivery check — the run that reported 0 repos as success")
_dc_script = ROOT / ".claude" / "skills" / "audit-fleet" / "delivery_check.py"
check(_dc_script.name in _bat_text and _dc_script.exists(),
      "audit-fleet's delivery check script exists at the path the launcher names")

_h.report_and_exit("test_delivery_checks")
