"""Tests for hooks/chief_inbox.py (fleet-config#999), through the real hook modules.

Drives Claude's `session_state`, Codex's `session_state_codex` and Pi's
`session_state_pi` as subprocesses against a temp `CLAUDE_HOOKS_STATE_DIR`,
for the four registry cases -- managed, not launcher-spawned, launcher-spawned
but not dispatched, and an unreadable registry -- and asserts exactly one
event file with the right fields, or none. Every hook still exits 0.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/unit/chief_ops/test_chief_inbox.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "tests"))
from acceptance.shared import HOOKS, PYTHON, hook_env  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

sys.path.insert(0, str(REPO / "hooks"))
import _lib  # noqa: E402

_h = CheckHarness()
check = _h.check

WORKER_SID = "a1b2c3d4e5f60718293a4b5c6d7e8f90"


def drive(hook: str, payload: dict, state: Path, launcher_sid: str = "", agent: str = "",
          entrypoint: str = "") -> subprocess.CompletedProcess:
    env = hook_env({"CLAUDE_HOOKS_STATE_DIR": str(state),
                    "CLAUDE_SESSIONS_DIR": str(state / "no-sessions"),
                    "APP_LAUNCHER_AGENT": agent})
    if launcher_sid:
        env["APP_LAUNCHER_SESSION_ID"] = launcher_sid
    if entrypoint:
        env["CLAUDE_CODE_ENTRYPOINT"] = entrypoint
    # Both legs pinned to UTF-8: the hooks log emoji, and the console code page
    # (cp1252) cannot decode them, which left `stderr` None.
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([PYTHON, str(HOOKS / f"{hook}.py")], input=json.dumps(payload),
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=30, env=env, creationflags=_lib.NO_WINDOW)


def events(state: Path) -> list:
    inbox = state / "chief-inbox"
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(inbox.glob("*.json"))] \
        if inbox.is_dir() else []


def fresh_state(registry) -> Path:
    state = Path(tempfile.mkdtemp(prefix="chief_inbox_"))
    if registry is not None:
        (state / "chief-managed.json").write_text(registry, encoding="utf-8")
    return state


MANAGED = json.dumps({WORKER_SID: {"repo": "fleet-config", "number": 999,
                                   "dispatched_at": "2026-09-27T10:00:00Z"}})
OTHER = json.dumps({"someone-else": {"repo": "x", "number": 1, "dispatched_at": "2026-09-27T10:00:00Z"}})

claude = lambda event: {"hook_event_name": event, "session_id": "claude-uuid", "cwd": str(REPO)}  # noqa: E731
pi = lambda event: {"event": event, "session_id": "pi-uuid", "cwd": str(REPO)}  # noqa: E731

HARNESSES = (
    # label, hook, payload(turn-end), payload(exit), default agent
    ("Claude", "session_state", claude("Stop"), claude("SessionEnd"), "claude"),
    ("Codex", "session_state_codex", claude("Stop"), claude("SessionEnd"), "codex"),
    ("Pi", "session_state_pi", pi("agent_settled"), pi("session_shutdown"), "pi"),
)

for label, hook, stop_payload, end_payload, default_agent in HARNESSES:
    # Managed worker: one row per event, carrying the dispatched issue.
    for event_name, payload in (("Stop", stop_payload), ("SessionEnd", end_payload)):
        state = fresh_state(MANAGED)
        try:
            res = drive(hook, payload, state, launcher_sid=WORKER_SID)
            rows = events(state)
            check(res.returncode == 0 and len(rows) == 1,
                  f"{label} {event_name}, managed: exactly one inbox event (exit {res.returncode}, {len(rows)} rows; "
                  f"the hook said: {res.stderr.strip()[-600:]!a})")
            row = rows[0] if rows else {}
            check(row.get("event") == event_name and row.get("launcher_sid") == WORKER_SID
                  and row.get("repo") == "fleet-config" and row.get("number") == 999
                  and row.get("agent") == default_agent and row.get("ts"),
                  f"{label} {event_name}, managed: event/sid/repo/number/agent/ts are right ({row})")
        finally:
            remove_dir(state)

    # The launcher's own agent stamp wins over the adapter default.
    state = fresh_state(MANAGED)
    try:
        drive(hook, stop_payload, state, launcher_sid=WORKER_SID, agent="Codex")
        rows = events(state)
        check(rows and rows[0].get("agent") == "codex",
              f"{label}: APP_LAUNCHER_AGENT names the agent when stamped")
    finally:
        remove_dir(state)

    # Human-started (no launcher sid), launcher-spawned but not dispatched,
    # and an absent registry all write nothing.
    for case, registry, sid in (("not launcher-spawned", MANAGED, ""),
                                ("not dispatched", OTHER, WORKER_SID),
                                ("no registry yet", None, WORKER_SID)):
        state = fresh_state(registry)
        try:
            res = drive(hook, stop_payload, state, launcher_sid=sid)
            check(res.returncode == 0 and events(state) == [],
                  f"{label} Stop, {case}: no inbox event, hook exits 0")
        finally:
            remove_dir(state)

    # Unreadable registry: undetermined is logged, never folded into not-managed.
    state = fresh_state("{not json")
    try:
        res = drive(hook, stop_payload, state, launcher_sid=WORKER_SID)
        check(res.returncode == 0 and events(state) == [],
              f"{label} Stop, malformed registry: nothing written, hook exits 0")
        check("undetermined" in res.stderr,
              f"{label} Stop, malformed registry: logs an undetermined line ({res.stderr.strip()[:120]!r})")
    finally:
        remove_dir(state)

# A `claude -p` child spawned inside a managed lane inherits the lane's
# APP_LAUNCHER_SESSION_ID; Claude Code stamps it CLAUDE_CODE_ENTRYPOINT=sdk-cli
# (probed live, fleet-config#1281). Its turn/session end is not the lane's, and
# its Board row must not carry the lane's launcher id (the exact join would
# hand the lane's card the child's status and transcript).
for event_name in ("Stop", "SessionEnd"):
    state = fresh_state(MANAGED)
    try:
        res = drive("session_state", claude(event_name), state, launcher_sid=WORKER_SID, entrypoint="sdk-cli")
        check(res.returncode == 0 and events(state) == [],
              f"Claude {event_name}, print-mode child of a managed lane: no inbox event under the parent's sid")
    finally:
        remove_dir(state)
    # The lane itself (interactive `cli`) still reports its own turn/session end.
    state = fresh_state(MANAGED)
    try:
        drive("session_state", claude(event_name), state, launcher_sid=WORKER_SID, entrypoint="cli")
        rows = events(state)
        check(len(rows) == 1 and rows[0].get("launcher_sid") == WORKER_SID,
              f"Claude {event_name}, the interactive lane itself: its own event is still written ({rows})")
    finally:
        remove_dir(state)

for entrypoint, expected in (("sdk-cli", None), ("cli", WORKER_SID)):
    state = fresh_state(MANAGED)
    try:
        drive("session_state", claude("UserPromptSubmit"), state, launcher_sid=WORKER_SID, entrypoint=entrypoint)
        board = json.loads((state / "sessions-state.json").read_text(encoding="utf-8"))
        stamped = (board.get("claude-uuid") or {}).get("launcher_session_id", "missing")
        check(stamped == expected,
              f"session_state row, entrypoint {entrypoint}: launcher_session_id is {expected!r} (got {stamped!r})")
    finally:
        remove_dir(state)

# A turn that is not a turn-end writes nothing even for a managed worker.
state = fresh_state(MANAGED)
try:
    drive("session_state", claude("UserPromptSubmit"), state, launcher_sid=WORKER_SID)
    check(events(state) == [], "Claude UserPromptSubmit, managed: no inbox event")
finally:
    remove_dir(state)

# Fail-open: an inbox path that cannot be a directory never breaks the hook.
state = fresh_state(MANAGED)
try:
    (state / "chief-inbox").write_text("a file where the dir should be", encoding="utf-8")
    res = drive("session_state", claude("Stop"), state, launcher_sid=WORKER_SID)
    check(res.returncode == 0, f"unwritable inbox: the worker's Stop still exits 0 (exit {res.returncode})")
finally:
    remove_dir(state)

# ---- mailbox v2 fields (fleet-config#1455), through the same real adapters ----

import re  # noqa: E402

import chief_inbox  # noqa: E402

DISPATCHED = json.dumps({WORKER_SID: {"repo": "fleet-config", "number": 1455,
                                      "dispatched_at": "2026-10-16T10:00:00Z", "dispatch_id": "d" * 32}})
REPLY = "Built it.\nPR #1 is open; review, then /issue-finish."


def files(state: Path) -> list:
    inbox = state / "chief-inbox"
    return sorted(p.name for p in inbox.glob("*.json")) if inbox.is_dir() else []


V2_CASES = (
    # label, hook, turn-end payload carrying the harness's own reply field
    ("Claude", "session_state", {**claude("Stop"), "last_assistant_message": REPLY}),
    ("Codex", "session_state_codex", {**claude("Stop"), "last_assistant_message": REPLY}),
    ("Pi", "session_state_pi", {**pi("agent_settled"), "last_assistant_message": REPLY}),
)
for label, hook, payload in V2_CASES:
    state = fresh_state(DISPATCHED)
    try:
        drive(hook, payload, state, launcher_sid=WORKER_SID)
        rows, names = events(state), files(state)
        row = rows[0] if rows else {}
        check(len(names) == 1 and re.fullmatch(r"\d{13}-[0-9a-f]{32}\.json", names[0])
              and names[0][14:-5] == row.get("id"),
              f"{label} v2: the file is <published_ms>-<id>.json and the id matches ({names})")
        check(row.get("v") == 2 and row.get("kind") == "turn-end" and row.get("event") == "Stop"
              and row.get("dispatch_id") == "d" * 32,
              f"{label} v2: v, kind, the v1 event and the dispatch's dispatch_id ({row})")
        check(row.get("excerpt") == REPLY.strip() and row.get("excerpt_source") == "payload"
              and "excerpt_unavailable" not in row,
              f"{label} v2: the excerpt is the harness's own final-reply field ({row.get('excerpt')!r})")
    finally:
        remove_dir(state)

# Session end, a row with no dispatch_id, and no reply source at all.
for label, hook, payload in (("Claude", "session_state", claude("SessionEnd")),
                             ("Pi", "session_state_pi", pi("session_shutdown"))):
    state = fresh_state(MANAGED)
    try:
        drive(hook, payload, state, launcher_sid=WORKER_SID)
        row = (events(state) or [{}])[0]
        check(row.get("kind") == "session-end" and row.get("dispatch_id") is None
              and row.get("excerpt") is None and row.get("excerpt_unavailable"),
              f"{label} v2 exit: kind session-end, dispatch_id null, excerpt null with a reason ({row})")
    finally:
        remove_dir(state)

# Transcript fallback: Claude/Pi/Codex on-disk shapes, an empty reply field,
# truncation, an unreadable path and a tail with no reply -- never "".
tmp = Path(tempfile.mkdtemp(prefix="chief_inbox_tx_"))
try:
    long_reply = "x" * 1000 + "END" + "y" * 1000
    shapes = {
        "claude": [{"type": "user", "message": {"role": "user", "content": "go"}},
                   {"type": "assistant", "message": {"role": "assistant", "content": [
                       {"type": "text", "text": "Claude final"}, {"type": "tool_use", "name": "x"}]}},
                   {"type": "system", "subtype": "stop"}],
        "pi": [{"type": "message", "message": {"role": "assistant", "content": [
                   {"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "Pi final"}]}},
               {"type": "message", "message": {"role": "toolResult", "content": []}}],
        "codex": [{"type": "response_item", "payload": {"type": "message", "role": "assistant",
                                                        "content": [{"type": "output_text", "text": "Codex final"}]}},
                  {"type": "event_msg", "payload": {"type": "token_count"}}],
        "long": [{"type": "assistant", "message": {"role": "assistant", "content": long_reply}}],
        "none": [{"type": "user", "message": {"role": "user", "content": "only a prompt"}}],
    }
    paths = {}
    for name, lines in shapes.items():
        paths[name] = tmp / f"{name}.jsonl"
        paths[name].write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    for name, expected in (("claude", "Claude final"), ("pi", "Pi final"), ("codex", "Codex final")):
        got = chief_inbox.excerpt_fields({"last_assistant_message": "  ", "transcript_path": str(paths[name])})
        check(got == {"excerpt": expected, "excerpt_source": "transcript"},
              f"excerpt: a blank reply field falls back to the {name} transcript's last reply ({got})")
    got = chief_inbox.excerpt_fields({"transcript_path": str(paths["long"])})
    check(len(got["excerpt"]) == chief_inbox.EXCERPT_CHARS and got["excerpt"].endswith("y" * 1000),
          "excerpt: bounded to the last EXCERPT_CHARS characters of the reply")
    for case, payload in (("no transcript reply", {"transcript_path": str(paths["none"])}),
                          ("unreadable transcript", {"transcript_path": str(tmp / "missing.jsonl")}),
                          ("no source at all", {})):
        got = chief_inbox.excerpt_fields(payload)
        check(got.get("excerpt") is None and isinstance(got.get("excerpt_unavailable"), str)
              and got["excerpt_unavailable"],
              f"excerpt, {case}: null with a reason, never an empty string ({got})")
    # The tail read is bounded: a reply older than the window is not found.
    big = tmp / "big.jsonl"
    big.write_text(json.dumps(shapes["claude"][1]) + "\n"
                   + json.dumps({"type": "user", "message": {"role": "user", "content": "p" * chief_inbox.TRANSCRIPT_TAIL_BYTES}})
                   + "\n", encoding="utf-8")
    got = chief_inbox.excerpt_fields({"transcript_path": str(big)})
    check(got.get("excerpt") is None and "KiB" in got.get("excerpt_unavailable", ""),
          f"excerpt: only the last TRANSCRIPT_TAIL_BYTES are read ({got.get('excerpt_unavailable')})")
finally:
    remove_dir(tmp)

# ---- agy lanes (fleet-config#2473): the real plugin wiring, live-captured payloads ----
# The plugin pipes agy's own payloads into `session_state`, so the turn start
# and end come from tests/fixtures/agy_1_5_26/ unchanged except for the paths.
AGY_PLUGIN = json.loads((REPO / "hooks" / "agents" / "agy" / "fleet-session-state" / "hooks.json")
                        .read_text(encoding="utf-8"))
wired = {event: [h.get("command", "") for h in handlers]
         for spec in AGY_PLUGIN.values() for event, handlers in spec.items()}
# Stop also runs chief_waiter_stop after it: the lane compact hold.
check(sorted(wired) == ["PreInvocation", "Stop"]
      and all(cmds[0].endswith("/hooks/session_state.py") for cmds in wired.values())
      and len(wired["PreInvocation"]) == 1
      and [c.rsplit("/", 1)[-1] for c in wired["Stop"][1:]] == ["chief_waiter_stop.py"],
      f"agy plugin: PreInvocation and Stop, and only those, run session_state.py first ({wired})")

import contextlib  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402

import session_state  # noqa: E402

AGY_FIXTURES = REPO / "tests" / "fixtures" / "agy_1_5_26"
tmp = Path(tempfile.mkdtemp(prefix="chief_inbox_agy_"))
try:
    transcript = tmp / "transcript_full.jsonl"
    transcript.write_text("\n".join(json.dumps(line) for line in (
        {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": "go"},
        {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "content": "Agy final"},
        {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "content": None,
         "tool_calls": [{"name": "run_command"}]},
        {"step_index": 3, "source": "MODEL", "type": "RUN_COMMAND", "status": "DONE", "content": "output"},
    )) + "\n", encoding="utf-8")

    def agy(name: str) -> dict:
        payload = json.loads((AGY_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
        return {**payload, "cwd": str(REPO), "transcriptPath": str(transcript)}

    def drive_here(payload: dict, state: Path) -> tuple:
        """`session_state.main()` in this process: (exit code, stdout). Same code as the plugin's
        command, without a process per event; the wiring check above covers the command itself."""
        saved = dict(os.environ)
        os.environ.update({"CLAUDE_HOOKS_STATE_DIR": str(state), "CLAUDE_SESSIONS_DIR": str(state / "no-sessions"),
                           "APP_LAUNCHER_SESSION_ID": WORKER_SID})
        for name in ("APP_LAUNCHER_AGENT", "CLAUDE_CODE_ENTRYPOINT"):
            os.environ.pop(name, None)
        out, stdin = io.StringIO(), sys.stdin
        sys.stdin = io.StringIO(json.dumps(payload))
        code = None
        try:
            with contextlib.redirect_stdout(out):
                session_state.main()
        except SystemExit as exc:
            code = exc.code
        finally:
            sys.stdin = stdin
            os.environ.clear()
            os.environ.update(saved)
        return code, out.getvalue()

    def agy_row(state: Path) -> dict:
        board = state / "sessions-state.json"
        rows = json.loads(board.read_text(encoding="utf-8")) if board.is_file() else {}
        return rows.get("agy-conv-1") or {}

    state = fresh_state(DISPATCHED)
    try:
        drive_here(agy("PreInvocation_0"), state)
        row = agy_row(state)
        check(row.get("status") == "working" and row.get("agent") == "antigravity" and events(state) == [],
              f"agy turn start: the Board row reads working, agent antigravity, no inbox event ({row})")
        code, stdout = drive_here(agy("Stop"), state)
        row, rows = agy_row(state), events(state)
        check(code == 0 and stdout == "" and row.get("status") == "needs-you",
              f"agy turn end: the row reads needs-you, exit 0 and no stdout for agy's strict parser ({row})")
        event = rows[0] if len(rows) == 1 else {}
        check(event.get("kind") == "turn-end" and event.get("agent") == "antigravity"
              and event.get("dispatch_id") == "d" * 32
              and event.get("excerpt") == "Agy final" and event.get("excerpt_source") == "transcript",
              f"agy turn end: one turn-end carrying the reply from agy's transcript ({rows})")
        # agy has no idle or session-end event: nothing it does send may stand in for one.
        for name in ("PreInvocation_1", "PostInvocation_0", "PostInvocation_1", "SessionStart"):
            drive_here(agy(name), state)
        row = agy_row(state)
        check(row.get("status") == "needs-you" and len(events(state)) == 1,
              f"agy later invocations and SessionStart: no guessed idle/working/ended state, no event ({row})")
    finally:
        remove_dir(state)
finally:
    remove_dir(tmp)

# --- busy tag + 45 s debounce (fleet-config#1745), via the in-process API ---
import os  # noqa: E402
import time  # noqa: E402

import chief_inbox  # noqa: E402

# pid -> (ppid, name): hook 10 under shim 5 under agent 2; the agent also has children.
ME = 10
base = {1: (0, "explorer"), 2: (1, "claude"), 5: (2, "powershell"), ME: (5, "python")}
idle = dict(base)
busy_shell = {**base, 20: (2, "bash")}
busy_deep = {**base, 20: (2, "conhost"), 21: (20, "pytest")}
check(chief_inbox.worker_is_busy(idle, ME) is False, "busy: only the hook's own chain under the agent is idle")
check(chief_inbox.worker_is_busy(busy_shell, ME) is True, "busy: a child shell under the agent is busy")
check(chief_inbox.worker_is_busy(busy_deep, ME) is True, "busy: a grandchild test runner is busy")
check(chief_inbox.worker_is_busy({1: (0, "explorer"), ME: (1, "python"), 20: (1, "bash")}, ME) is False,
      "busy: no agent ancestor falls back to not busy")
check(chief_inbox.worker_is_busy({**busy_shell, 2: (1, "agy")}, ME) is True,
      "busy: agy is recognised as the agent above the hook")
check(chief_inbox.worker_is_busy({}, ME) is False, "busy: an empty/unreadable table falls back to not busy")
check(chief_inbox.worker_is_busy(None, ME) in (True, False), "busy: the real process table read never raises")
# The agent starts every Stop hook at once, and the status line around the same time.
_PS = "C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -File C:/x/hooks/"
_GIT_BASH = '"C:\\Program Files\\Git\\bin\\bash.exe" -c '
hooks_only = {**base, 30: (2, "bash"), 31: (30, "powershell"), 32: (31, "python"), 40: (2, "bash"), 41: (40, "powershell")}
COMMANDS = {30: f'{_GIT_BASH}"{_PS}run-hook.ps1 -Hook chief_waiter_stop"',
            40: f'{_GIT_BASH}"{_PS}statusline-command.ps1"',
            20: f'{_GIT_BASH}"source /c/x/snapshot.sh || true && grep x hooks/run-hook.ps1"'}


def busy_among(table: dict, commands: dict) -> bool:
    prior = getattr(chief_inbox.process_table, "command_line", None)
    chief_inbox.process_table.command_line = lambda pid: commands.get(pid, "")
    try:
        return chief_inbox.worker_is_busy(table, ME)
    finally:
        chief_inbox.process_table.command_line = prior


check(busy_among(hooks_only, COMMANDS) is False, "busy: a sibling Stop hook and the status line are not work")
for name in ("bash", "pytest"):
    check(busy_among({**hooks_only, 20: (2, name)}, COMMANDS) is True, f"busy: a real {name} child beside the hooks is busy")
check(busy_among(hooks_only, {}) is True, "busy: a child whose command line cannot be read still counts")
_orig_table = chief_inbox._process_table


def _boom():
    raise OSError("snapshot denied")


chief_inbox._process_table = _boom
try:
    check(chief_inbox.worker_is_busy() is False, "busy: a failing process read falls back to not busy")
finally:
    chief_inbox._process_table = _orig_table


def record_with(state: Path, busy: bool, stamp_age: float = None) -> list:
    os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(state)
    os.environ["CLAUDE_SESSIONS_DIR"] = str(state / "no-sessions")
    os.environ["APP_LAUNCHER_SESSION_ID"] = WORKER_SID
    os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
    chief_inbox.worker_is_busy = lambda *a, **k: busy
    try:
        if stamp_age is not None:
            stamp = chief_inbox.inbox_dir() / f".turn-end-{WORKER_SID}"
            stamp.parent.mkdir(parents=True, exist_ok=True)
            stamp.write_text("", encoding="utf-8")
            os.utime(stamp, (time.time() - stamp_age,) * 2)
        chief_inbox.record(claude("Stop"), "Stop")
        return events(state)
    finally:
        chief_inbox.worker_is_busy = _real_busy


_real_busy = chief_inbox.worker_is_busy
for busy in (True, False):
    state = fresh_state(MANAGED)
    try:
        rows = record_with(state, busy)
        check(len(rows) == 1 and bool(rows[0].get("busy")) is busy,
              f"turn-end with busy={busy}: one event, busy tag matches ({rows})")
        if busy:
            sys.path.insert(0, str(REPO / "skills" / "_lib"))
            from chief.mailbox import format_mailbox_batch  # noqa: E402
            check("(busy)" in format_mailbox_batch([{**rows[0], "id": "x"}], [], 0), "inbox batch shows (busy)")
        rows = record_with(state, busy)
        check(len(rows) == 1, f"second turn-end within 45 s is debounced ({len(rows)} events)")
    finally:
        remove_dir(state)
state = fresh_state(MANAGED)
try:
    rows = record_with(state, False, stamp_age=chief_inbox.TURN_END_DEBOUNCE_SECONDS + 5)
    check(len(rows) == 1, "turn-end after the debounce window is written")
finally:
    remove_dir(state)

# session-end is published once per session and never tagged.
state = fresh_state(MANAGED)
try:
    os.environ.update({"CLAUDE_HOOKS_STATE_DIR": str(state), "CLAUDE_SESSIONS_DIR": str(state / "none"),
                       "APP_LAUNCHER_SESSION_ID": WORKER_SID})
    chief_inbox.worker_is_busy = lambda *a, **k: True
    chief_inbox.record(claude("Stop"), "Stop")
    chief_inbox.record(claude("SessionEnd"), "SessionEnd")
    chief_inbox.record(claude("SessionEnd"), "SessionEnd")
    rows = events(state)
    ends = [r for r in rows if r["kind"] == "session-end"]
    check(len(ends) == 1 and not any(r.get("busy") for r in ends),
          f"session-end: published once, never tagged busy ({len(ends)} events)")
finally:
    chief_inbox.worker_is_busy = _real_busy
    remove_dir(state)

# --- nested headless probes (fleet-config#2545): a CLI a lane runs inherits its sid ---
# pid -> (ppid, name) chains above this test process, which stands in for the hook.
HOOK = os.getpid()
GONE = 999_999_999  # a parent pid no longer in the process table
LANE = {1: (0, "pythonw"), 2: (1, "cmd"), 3: (2, "claude"), 4: (3, "bash")}
NESTED = {
    "Pi probe (node) under a Claude lane": {**LANE, 5: (4, "node"), HOOK: (5, "python")},
    "Codex probe under a Claude lane": {**LANE, 5: (4, "codex"), 6: (5, "powershell"), HOOK: (6, "python")},
    "claude -p probe run from a lane's script": {**LANE, 5: (4, "python"), 6: (5, "claude"), HOOK: (6, "bash")},
    # Git Bash runs an `env`/`timeout` prefix or a pipeline through intermediates
    # that exit while the probe runs (fleet-config#2640): the lane is out of sight.
    "agy probe through env, its Git Bash parent gone": {5: (GONE, "env"), 6: (5, "agy"),
                                                         7: (6, "powershell"), HOOK: (7, "python")},
    "agy probe through timeout, its Git Bash parent gone": {4: (GONE, "timeout"), 5: (4, "timeout"),
                                                            6: (5, "agy"), HOOK: (6, "python")},
    "Pi probe from a pipeline, its Git Bash parent gone": {4: (GONE, "bash"), 5: (4, "node"),
                                                           HOOK: (5, "python")},
    # A probe started detached (Start-Process, a script whose parent returned):
    # live-captured chain python <- python <- cmd <- agy <- gone, no shell left to see.
    "agy probe started detached, its parent gone": {4: (GONE, "agy"), 5: (4, "cmd"), 6: (5, "python"),
                                                    HOOK: (6, "python")},
    "Codex probe started detached, its parent gone": {4: (GONE, "codex"), 5: (4, "powershell"),
                                                      HOOK: (5, "python")},
}
NOT_NESTED = {
    "the Claude lane itself": {**LANE, HOOK: (4, "python")},
    "a Pi lane (node under the session host)": {1: (0, "pythonw"), 2: (1, "cmd"), 3: (2, "node"), HOOK: (3, "python")},
    "a lane agent behind its own wrapper": {1: (0, "pythonw"), 2: (1, "node"), 3: (2, "codex"), HOOK: (3, "python")},
    "an agy lane whose session host's own parent is gone": {1: (GONE, "pythonw"), 2: (1, "cmd"), 3: (2, "agy"),
                                                            4: (3, "powershell"), HOOK: (4, "python")},
    "a lane agent under an unrecognised live parent": {1: (GONE, "wezterm"), 2: (1, "codex"), HOOK: (2, "python")},
    # A chain that ends at pid 0 is an unreadable table, not a vanished parent: write.
    "an agent whose ancestry ends at pid 0": {1: (0, "agy"), 2: (1, "cmd"), HOOK: (2, "python")},
}


def record_under(table, event: str, started=lambda pid: None) -> tuple:
    """`record` with this process table and these start times: (events written, captured log text)."""
    state = fresh_state(MANAGED)
    os.environ.update({"CLAUDE_HOOKS_STATE_DIR": str(state), "CLAUDE_SESSIONS_DIR": str(state / "none"),
                       "APP_LAUNCHER_SESSION_ID": WORKER_SID})
    os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
    chief_inbox._process_table = table if callable(table) else (lambda: table)
    chief_inbox._process_started = started  # the table's small pids may be real processes on this machine
    log = io.StringIO()
    handler = logging.StreamHandler(log)
    chief_inbox.logger.addHandler(handler)
    try:
        chief_inbox.record(claude(event), event)
        return events(state), log.getvalue()
    finally:
        chief_inbox.logger.removeHandler(handler)
        chief_inbox._process_table = _orig_table
        chief_inbox._process_started = _orig_started
        remove_dir(state)


# Windows keeps a dead parent's number in its child and gives it to a new process, so a chain can seem to go on into
# an unrelated one. Pid 9 below took the number of a parent that is gone: it started after its "child".
REUSED_START = {9: 500, 1: 100, 2: 110, 3: 120, 4: 130, HOOK: 140}
REUSED = {
    "a lane whose session host's dead parent became a claude": (
        {9: (0, "claude"), 1: (9, "pythonw"), 2: (1, "cmd"), 3: (2, "claude"), 4: (3, "bash"), HOOK: (4, "python")}, 1),
    "a detached probe whose dead parent became an unrelated process": (
        {9: (0, "svchost"), 1: (9, "agy"), 2: (1, "cmd"), HOOK: (2, "python")}, 0),
}
_orig_started = chief_inbox._process_started

import logging  # noqa: E402

chief_inbox.logger.setLevel(logging.INFO)
for case, table in NESTED.items():
    for event_name in ("Stop", "SessionEnd"):
        rows, log = record_under(table, event_name)
        check(rows == [] and "nested" in log,
              f"{case}, {event_name}: no event under the lane's sid, and the skip is logged ({rows}, {log.strip()!a})")
for case, table in NOT_NESTED.items():
    for event_name in ("Stop", "SessionEnd"):
        rows, _log = record_under(table, event_name)
        check(len(rows) == 1 and rows[0].get("launcher_sid") == WORKER_SID,
              f"{case}, {event_name}: its own event is published ({rows})")
for case, (table, published) in REUSED.items():
    for event_name in ("Stop", "SessionEnd"):
        rows, log = record_under(table, event_name, REUSED_START.get)
        check(len(rows) == published, f"{case}, {event_name}: {published} event(s) ({rows}, {log.strip()!a})")
if sys.platform == "win32":
    child = subprocess.Popen([PYTHON, "-c", "input()"], stdin=subprocess.PIPE, creationflags=_lib.NO_WINDOW)
    try:
        mine, its = chief_inbox._process_started(os.getpid()), chief_inbox._process_started(child.pid)
        check(mine is not None and its is not None and mine < its, f"a child reads as started after its parent ({mine}, {its})")
    finally:
        child.communicate(b"\n", timeout=30)
check(chief_inbox._process_started(GONE) is None, "a process that is gone has no start time, so the walk keeps its answer")
rows, log = record_under(_boom, "Stop")
check(rows == [] and "undetermined" in log,
      f"an unreadable process table: nothing written, logged as undetermined ({rows}, {log.strip()!a})")

_h.report_and_exit("test_chief_inbox")
