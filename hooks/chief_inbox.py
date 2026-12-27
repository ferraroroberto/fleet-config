"""Chief inbox: a chief-managed worker's turn-end becomes a wake event.

The chief used to learn that a dispatched worker finished, asked a question,
or gave up only on its next timed poll -- up to ten minutes later. Workers
already emit the exact signal: their turn ending. `AskUserQuestion` is blocked
in chief-managed sessions, so a worker asks in plain output and then
ends its turn; `Stop` covers finished, question and gave-up alike, and the
chief tells them apart by reading the exchange.

`record()` is called from the Board adapters' turn-end/exit paths
(`session_state`, `session_state_codex`, `session_state_pi`). agy reaches
`session_state` through the `hooks/agents/agy/fleet-session-state` plugin and
has no session-end event, so an agy lane publishes turn-ends only; its end
comes from the launcher's reaper. A worker blocked on a
permission gate writes a ``needs-input`` event the same way, through
``notify_on_idle.chief_needs_input``. It writes one small
event file per event into ``state_dir()/chief-inbox/``; the chief's
``chief_ops.py inbox`` claims them by rename, and the doorbell (or a waiter's exit)
wakes the chief (a background task's exit is the one wake it trusts).

Why a directory of files rather than one ``.jsonl``: on Windows a file another
process holds open for append cannot be renamed, so a single shared log would
make "claim atomically" and "append concurrently" fight. One file per event,
published by temp-file-then-rename, makes claim-exactly-once a plain rename.

Mailbox v2 adds a stable ``id`` (also the file name's
suffix: ``<published_ms>-<id>.json``), a ``kind``, the dispatch's
``dispatch_id`` and a bounded ``excerpt`` of the worker's final reply, so a
re-delivered event can be deduped and the chief rarely needs ``exchange``.
``event`` stays for the v1 reader. The cross-repo contract -- layout, schema,
the pending rule a second reader counts by -- is ``docs/chief-mailbox.md``.

Cheap and fail-open by construction: a session without
``APP_LAUNCHER_SESSION_ID`` (every human-started one), or a print-mode child
that only inherited it, returns before any I/O. A headless probe of any
other agent CLI also inherits it, so a managed session's event is published
only when no second agent runs above the hook's own and its agent is not
started from a shell whose parent is gone (``outer_agent``; one process
snapshot, shared with the busy check);
the worker path is one small file write -- no subprocess, no network -- plus,
only when the payload carries no reply text, one bounded transcript tail read
(``TRANSCRIPT_TAIL_BYTES``). An
unreadable registry is logged as undetermined and writes nothing: "could not
tell" is never folded into "not managed".
"""

from __future__ import annotations

import json
import logging
import os
import stat
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib  # noqa: E402
import runtime_files  # noqa: E402

logger = logging.getLogger("fleet_hooks")

INBOX_DIRNAME = "chief-inbox"
TURN_END = "Stop"
SESSION_END = "SessionEnd"
SCHEMA_VERSION = 2
# v1 `event` -> v2 `kind`. A needs-input event keeps its harness's own `event`
# (`Notification` / `PermissionRequest`) and passes `kind=NEEDS_INPUT`.
KINDS = {TURN_END: "turn-end", SESSION_END: "session-end"}
NEEDS_INPUT = "needs-input"
EXCERPT_CHARS = 1500
# A needs-input excerpt is the hook's classified prompt line, bounded as the
# typed `say` message it replaces was.
NEEDS_INPUT_EXCERPT_CHARS = 300
# A transcript tail read on the worker's Stop stays bounded however long the
# session ran; an assistant record larger than this is reported unavailable.
TRANSCRIPT_TAIL_BYTES = 256 * 1024
# A needs-input line naming the pending call: the tool name
# and its detail are capped so the whole line fits NEEDS_INPUT_EXCERPT_CHARS.
PENDING_TOOL_CHARS = 40
PENDING_DETAIL_CHARS = 200
# Only sub-agents active this recently can hold the gate; a lane runs a few at once.
SUBAGENT_RECENT_SECONDS = 600
MAX_SUBAGENT_READS = 8
# A delegation call stays pending for as long as its sub-agent runs, so on the
# parent it is never the call the gate is on.
_DELEGATION_TOOLS = ("Agent", "Task")
_CALL_DETAIL_KEYS = ("command", "file_path", "path", "notebook_path", "url", "pattern", "query")


# A second turn-end from one session inside this window is the same pause.
TURN_END_DEBOUNCE_SECONDS = 45
# Cross-repo marks in the inbox (docs/chief-mailbox.md, "Session-end and stop marks"):
# a session-end was published for this sid; the chief stopped this sid.
SESSION_END_STAMP = ".session-end-{sid}.stamp"
STOPPED_STAMP = ".stopped-{sid}.stamp"
# `SessionEnd` reasons after which the same launcher session goes on.
CONTINUING_REASONS = frozenset({"clear", "resume"})
# Image names (lower-case, no extension) that mean "the worker has work running".
BUSY_CHILD_NAMES = frozenset({
    "cmd", "powershell", "pwsh", "bash", "sh", "zsh", "python", "pythonw", "python3",
    "node", "npm", "npx", "pytest", "git", "curl", "uv", "pip",
})
# Names that identify the agent process itself when walking up from the hook.
AGENT_NAMES = frozenset({"claude", "codex", "grok", "pi", "agy"})
# Agents a lane may start a headless probe of. The npm-installed CLIs (Pi,
# Gemini) run as `node`, which in a hook's ancestry is always an agent host.
NESTING_AGENT_NAMES = AGENT_NAMES | {"gemini", "node"}
PROCESS_CHAIN_MAX = 64
# Shells and launch utilities a tool call starts a probe through. Git Bash runs
# a pipeline or an `env`/`timeout` prefix through intermediates that exit while
# the probe runs, so a probe's walk can end in these with its lane out of sight;
# a lane's own walk always reaches the live session host above them.
LAUNCH_SHELL_NAMES = frozenset({
    "bash", "sh", "zsh", "dash", "fish", "env", "timeout", "nohup", "nice", "time",
    "xargs", "winpty", "script", "cmd", "powershell", "pwsh",
})
# agy's model-reply step in transcript_full.jsonl (agy 1.5).
AGY_REPLY_TYPE = "PLANNER_RESPONSE"
PROCESS_SNAPSHOT_MAX = 20000


def inbox_dir() -> Path:
    """Resolved at call time so a ``CLAUDE_HOOKS_STATE_DIR`` override wins."""
    return _lib.state_dir() / INBOX_DIRNAME


def _content_text(content: Any) -> str:
    """Text of a message's ``content``: a string, or the ``text`` of its text blocks."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = [block.get("text") for block in content
             if isinstance(block, dict) and block.get("type") in ("text", "output_text")]
    return "\n".join(part for part in parts if isinstance(part, str) and part)


def _assistant_text(entry: Any) -> str:
    """Assistant reply text of one transcript line, or ``""``.

    One reader for the four on-disk shapes: Claude (``type: assistant``,
    ``message``), Pi (``type: message``, ``message.role``), a Codex rollout
    (``type: response_item``, ``payload.role``) and agy's
    ``transcript_full.jsonl`` (``type: PLANNER_RESPONSE``, ``content`` a
    string; a tool-call-only step carries ``content: null``).
    """
    if not isinstance(entry, dict):
        return ""
    if entry.get("type") == AGY_REPLY_TYPE:
        content = entry.get("content")
        return content.strip() if isinstance(content, str) else ""
    for key in ("message", "payload"):
        message = entry.get(key)
        if isinstance(message, dict) and message.get("role") == "assistant":
            return _content_text(message.get("content")).strip()
    return ""


def _transcript_excerpt(path: str) -> Tuple[Optional[str], str]:
    """``(text, "")`` from the transcript's last assistant reply, or ``(None, reason)``."""
    try:
        with open(path, "rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - TRANSCRIPT_TAIL_BYTES))
            tail = handle.read()
    except OSError as exc:
        return None, f"transcript unreadable ({type(exc).__name__})"
    for line in reversed(_lib.split_jsonl(tail.decode("utf-8", errors="replace"))):
        try:
            text = _assistant_text(json.loads(line))
        except ValueError:
            continue  # the window's cut first line, or junk
        if text:
            return text, ""
    return None, f"no assistant reply in the transcript's last {TRANSCRIPT_TAIL_BYTES // 1024} KiB"


def _tail_lines(path: Path) -> Optional[list]:
    """The last ``TRANSCRIPT_TAIL_BYTES`` of ``path`` as text lines, or ``None`` if unreadable."""
    try:
        with open(path, "rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - TRANSCRIPT_TAIL_BYTES))
            tail = handle.read()
    except OSError:
        return None
    return _lib.split_jsonl(tail.decode("utf-8", errors="replace"))


def _call_detail(tool_input: Any) -> str:
    """One bounded line naming what a tool call acts on: its command, path or question."""
    if not isinstance(tool_input, dict):
        return ""
    value: Any = None
    for key in _CALL_DETAIL_KEYS:
        value = tool_input.get(key)
        if value:
            break
    if not value:
        questions = tool_input.get("questions")
        first = questions[0] if isinstance(questions, list) and questions else None
        value = first.get("question") if isinstance(first, dict) else None
    if not value:
        value = json.dumps(tool_input, ensure_ascii=False, default=str)
    return " ".join(str(value).split())[:PENDING_DETAIL_CHARS]


def _pending_calls(path: Path, who: str, skip_tools: Tuple[str, ...] = ()) -> list:
    """``[(timestamp, who, tool, detail)]`` for each ``tool_use`` in ``path``'s tail with no ``tool_result``.

    A call and its result are written in that order, so a call inside the
    window has its result inside it too: "no result here" means pending.
    ``skip_tools`` drops delegation calls whose result only arrives once a
    sub-agent ends -- pending, but not the call the gate is on.
    """
    lines = _tail_lines(path)
    if lines is None:
        return []
    calls: Dict[str, tuple] = {}
    answered = set()
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # the window's cut first line, or junk
        message = entry.get("message") if isinstance(entry, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and isinstance(block.get("id"), str):
                tool = str(block.get("name") or "?")[:PENDING_TOOL_CHARS]
                if tool not in skip_tools:
                    calls[block["id"]] = (str(entry.get("timestamp") or ""), who, tool,
                                          _call_detail(block.get("input")))
            elif block.get("type") == "tool_result":
                answered.add(block.get("tool_use_id"))
    return [call for call_id, call in calls.items() if call_id not in answered]


def pending_call_line(payload: Dict[str, Any], fallback: str) -> str:
    """The needs-input excerpt line naming the tool call a permission gate is on.

    The newest pending ``tool_use`` across the parent transcript and the
    sub-agent transcripts under ``<session_id>/subagents/`` touched in the last
    ``SUBAGENT_RECENT_SECONDS``: ``permission: <Tool> <detail> (parent)`` or
    ``(sub-agent <id8>)``. Nothing found is its own state, ``pending call:
    unknown``, followed by the best text the hook has and the source it came
    from (the payload's ``message``, else ``fallback``) -- never a bare idle
    line. Bounded tail reads only; the lookup is logged without the command
    text. Worker-derived text: for the chief mailbox only, never a terminal.
    """
    candidates: list = []
    reads = 0
    transcript = payload.get("transcript_path")
    if isinstance(transcript, str) and transcript:
        parent = Path(transcript)
        reads += 1
        candidates += _pending_calls(parent, "parent", skip_tools=_DELEGATION_TOOLS)
        session = payload.get("session_id")
        sub_dir = parent.parent / (session if isinstance(session, str) and session else parent.stem) / "subagents"
        now = datetime.now(timezone.utc).timestamp()
        try:
            recent = sorted(((p.stat().st_mtime, p) for p in sub_dir.glob("*.jsonl")), reverse=True)
        except OSError:
            recent = []
        for mtime, sub in recent[:MAX_SUBAGENT_READS]:
            if now - mtime > SUBAGENT_RECENT_SECONDS:
                break
            reads += 1
            agent_id = sub.stem[len("agent-"):] if sub.stem.startswith("agent-") else sub.stem
            candidates += _pending_calls(sub, f"sub-agent {agent_id[:8]}")
    if candidates:
        _ts, who, tool, detail = max(candidates, key=lambda call: call[0])
        logger.info("ℹ️ chief_inbox: pending call found: %s in %s (%d candidates, %d transcripts read)",
                    tool, who, len(candidates), reads)
        return f"permission: {' '.join(part for part in (tool, detail) if part)} ({who})"
    message = payload.get("message")
    if isinstance(message, str) and message.strip():
        known = f"payload message: {' '.join(message.split())[:PENDING_DETAIL_CHARS]}"
    else:
        known = f"default text: {fallback}"
    logger.info("ℹ️ chief_inbox: no pending call found (%d transcripts read) -- using the %s",
                reads, known.split(":", 1)[0])
    return f"pending call: unknown ({known})"


def excerpt_fields(payload: Dict[str, Any]) -> Dict[str, Any]:
    """The event's excerpt fields: the last ``EXCERPT_CHARS`` of the final reply.

    The harness's own last-assistant field first, else the tail of
    ``transcript_path``. Neither readable -> ``excerpt: None`` plus an
    ``excerpt_unavailable`` reason -- never an empty string, which would read
    as "the worker said nothing".
    """
    text = payload.get("last_assistant_message")
    if isinstance(text, str) and text.strip():
        return {"excerpt": text.strip()[-EXCERPT_CHARS:], "excerpt_source": "payload"}
    transcript = payload.get("transcript_path")
    if not (isinstance(transcript, str) and transcript):
        return {"excerpt": None, "excerpt_source": None,
                "excerpt_unavailable": "no last-assistant field and no transcript_path"}
    found, reason = _transcript_excerpt(transcript)
    if found:
        return {"excerpt": found[-EXCERPT_CHARS:], "excerpt_source": "transcript"}
    return {"excerpt": None, "excerpt_source": None, "excerpt_unavailable": reason}


def _process_table() -> Dict[int, Tuple[int, str]]:
    """``pid -> (ppid, lower-case name without extension)``; one read, no subprocess."""
    table: Dict[int, Tuple[int, str]] = {}
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class ENTRY(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                        ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            raise OSError("process snapshot failed")
        try:
            entry = ENTRY()
            entry.dwSize = ctypes.sizeof(ENTRY)
            ok = k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok and len(table) < PROCESS_SNAPSHOT_MAX:
                table[entry.th32ProcessID] = (entry.th32ParentProcessID,
                                              os.path.splitext(entry.szExeFile)[0].lower())
                ok = k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
        return table
    for stat in Path("/proc").glob("[0-9]*/stat"):
        raw = stat.read_text(encoding="utf-8", errors="replace")
        name, rest = raw[raw.index("(") + 1:raw.rindex(")")], raw[raw.rindex(")") + 2:].split()
        table[int(stat.parent.name)] = (int(rest[1]), name.lower())
    return table


def worker_is_busy(table: Optional[Dict[int, Tuple[int, str]]] = None, start_pid: Optional[int] = None) -> bool:
    """True when the agent above this hook still has a shell/test/node child running.

    Never raises: any failure, or no recognisable agent ancestor, returns False
    (today's behaviour: the event is written untagged).
    """
    try:
        table = _process_table() if table is None else table
        pid = os.getpid() if start_pid is None else start_pid
        chain = {pid}
        agent = None
        for _ in range(32):
            parent = table.get(pid, (0, ""))[0]
            if not parent or parent in chain or parent not in table:
                break
            chain.add(parent)
            if table[parent][1] in AGENT_NAMES:
                agent = parent
                break
            pid = parent
        if agent is None:
            return False
        children: Dict[int, list] = {}
        for child, (ppid, _name) in table.items():
            children.setdefault(ppid, []).append(child)
        stack = [c for c in children.get(agent, []) if c not in chain]
        seen = set()
        while stack:
            cur = stack.pop()
            if cur in seen or cur in chain:
                continue
            seen.add(cur)
            if table[cur][1] in BUSY_CHILD_NAMES:
                return True
            stack.extend(children.get(cur, []))
        return False
    except Exception as exc:  # noqa: BLE001 -- advisory; fall back to untagged
        logger.info("ℹ️ chief_inbox: busy check failed (%s) -- event written untagged", exc)
        return False


def _process_started(pid: int) -> Optional[int]:
    """When ``pid`` started (a FILETIME count), or ``None`` when that can't be read, as always off Windows,
    where an orphan is handed to a live parent and never keeps a dead one's number."""
    if sys.platform != "win32":
        return None
    import ctypes

    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        times = [ctypes.c_ulonglong() for _ in range(4)]
        read = k32.GetProcessTimes(ctypes.c_void_p(handle), *(ctypes.byref(t) for t in times))
        return times[0].value if read else None
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))


def _took_the_number(parent: int, child: int) -> bool:
    """True when ``parent`` is confirmed to have started after ``child``: Windows gave it a dead parent's number."""
    parent_started, child_started = _process_started(parent), _process_started(child)
    return parent_started is not None and child_started is not None and parent_started > child_started


def outer_agent(table: Dict[int, Tuple[int, str]], start_pid: int) -> Optional[Tuple[int, str]]:
    """``(pid, name)`` of what shows this hook's agent is a probe, else ``None``.

    A headless probe a lane runs (``pi -p``, ``codex exec``, ``agy -p``)
    inherits the lane's ``APP_LAUNCHER_SESSION_ID``, and only Claude marks its
    print mode in the environment, so the ancestry is what tells the probe from
    the lane: a lane's agent sits under the live session host, a probe's agent
    sits under the lane's. Adjacent agent processes are one agent (a node or
    shim wrapper starting the native binary). The answer is that second agent,
    or -- when the walk above the hook's agent passes only shells and launch
    utilities (``LAUNCH_SHELL_NAMES``) before its parent is gone -- the last of
    them: a Git Bash intermediate exited under a probe, and a lane's session
    host never is. An agent whose own parent is gone (a probe started detached,
    e.g. ``Start-Process``) is that agent; a chain ending at pid 0 is not
    evidence. A parent that started after its child only took a dead parent's
    number, so it counts as gone. Anything else above the agent counts as the host, so an
    unrecognised parent still publishes. This assumes the session host itself
    is not running under an agent session.
    """
    pid, chain, groups, previous_was_agent = start_pid, {start_pid}, 0, False
    host_seen, last, orphaned = False, None, False
    for _ in range(PROCESS_CHAIN_MAX):
        parent = table.get(pid, (0, ""))[0]
        if not parent or parent in chain or parent not in table or _took_the_number(parent, pid):
            orphaned = bool(parent) and parent not in chain
            break
        chain.add(parent)
        name = table[parent][1]
        is_agent = name in NESTING_AGENT_NAMES
        if is_agent and not previous_was_agent:
            groups += 1
            if groups == 2:
                return parent, name
        elif not is_agent and groups:
            last = (parent, name)
            host_seen = host_seen or name not in LAUNCH_SHELL_NAMES
        previous_was_agent = is_agent
        pid = parent
    else:
        return None
    if groups == 1 and not host_seen:
        if last is not None:
            return last
        if orphaned and previous_was_agent:
            return pid, table[pid][1]
    return None


def _debounced(directory: Path, sid: str, now: float) -> bool:
    """True when this session wrote a turn-end inside the debounce window; else stamps now."""
    stamp = directory / f".turn-end-{sid}"
    try:
        if now - stamp.stat().st_mtime < TURN_END_DEBOUNCE_SECONDS:
            return True
    except OSError:
        pass
    try:
        runtime_files.save_text(stamp, "", encoding="utf-8")
        os.utime(stamp, (now, now))
    except OSError as exc:
        logger.info("ℹ️ chief_inbox: debounce stamp not written (%s)", exc)
    return False


def _marked(mark: Path) -> bool:
    """True only when ``mark`` is confirmed present; "could not tell" publishes the event."""
    try:
        if stat.S_ISREG(mark.stat().st_mode):
            return True
        reason = "not a regular file"
    except FileNotFoundError:
        return False
    except OSError as exc:
        reason = type(exc).__name__
    logger.info("ℹ️ chief_inbox: dedupe not established, %s unreadable (%s) -- event kept", mark.name, reason)
    return False


def _suppressed(directory: Path, sid: str, event: str, final: bool) -> bool:
    """True when this event is not news: the chief stopped the sid, or its end is already published."""
    if _marked(directory / STOPPED_STAMP.format(sid=sid)):
        logger.info("ℹ️ chief_inbox: %s for %s skipped -- the chief stopped this session", event, sid)
        return True
    if final and _marked(directory / SESSION_END_STAMP.format(sid=sid)):
        logger.info("ℹ️ chief_inbox: %s for %s skipped -- its session-end is already published", event, sid)
        return True
    return False


def _after_publish(target: Path, sid: str, event: str, final: bool) -> Optional[Path]:
    """Stamp a published session-end, and take the event back when a stop landed meanwhile.

    ``stop`` marks, then sweeps; re-reading the mark here closes the gap where
    the first read missed the mark and the sweep missed the file. The stamp
    follows the publish, so a failed write never hides an end.
    """
    directory = target.parent
    if final:
        try:
            runtime_files.save_text(directory / SESSION_END_STAMP.format(sid=sid), "", encoding="utf-8")
        except OSError as exc:
            logger.info("ℹ️ chief_inbox: session-end stamp not written (%s)", exc)
    if not _marked(directory / STOPPED_STAMP.format(sid=sid)):
        return target
    try:
        target.unlink()
    except OSError as exc:  # claimed meanwhile, or held: the chief reads one event too many
        logger.info("ℹ️ chief_inbox: %s for %s not taken back (%s)", event, sid, exc)
        return target
    logger.info("ℹ️ chief_inbox: %s for %s taken back -- the chief stopped this session", event, sid)
    return None


def record(payload: Dict[str, Any], event: str, default_agent: str = "claude", *,
           kind: Optional[str] = None, prompt: Optional[str] = None) -> Optional[Path]:
    """Write one inbox event for this session's ``event``; the file, or ``None``.

    ``kind`` overrides the ``KINDS`` mapping; ``prompt`` is a needs-input
    event's excerpt (``excerpt_source: prompt``) in place of the final reply.
    """
    sid = _lib.own_launcher_session_id()
    if not sid:
        return None
    import notify_on_idle  # deferred: only launcher-spawned sessions pay for it

    row, reason = notify_on_idle.chief_managed_row()
    if reason == notify_on_idle.CHIEF_UNDETERMINED:
        logger.info("ℹ️ chief_inbox: chief-managed state undetermined for %s -- no %s event written",
                    sid, event)
        return None
    if row is None:
        return None
    try:
        table = _process_table()
    except Exception as exc:  # noqa: BLE001 -- "could not tell" is never "the lane itself"
        logger.info("ℹ️ chief_inbox: nesting undetermined for %s (process table unreadable: %s) -- "
                    "no %s event written", sid, exc, event)
        return None
    outer = outer_agent(table, os.getpid())
    if outer is not None:
        logger.info("ℹ️ chief_inbox: %s for %s skipped -- nested child: this hook's agent runs under "
                    "another agent or a shell whose lane is gone from view (%s, pid %d), not the lane "
                    "itself", event, sid, outer[1], outer[0])
        return None
    directory = inbox_dir()
    worker_end = kind is None and event in KINDS
    final = worker_end and event == SESSION_END and payload.get("reason") not in CONTINUING_REASONS
    if worker_end and _suppressed(directory, sid, event, final):
        return None
    agent = (os.environ.get("APP_LAUNCHER_AGENT", "").strip().lower()
             or _lib.payload_agent(payload) or default_agent)
    now = datetime.now(timezone.utc)
    event_id = uuid.uuid4().hex
    entry = {
        "v": SCHEMA_VERSION,
        "id": event_id,
        "kind": kind or KINDS.get(event, event),
        "event": event,
        "launcher_sid": sid,
        "repo": row.get("repo"),
        "number": row.get("number"),
        "agent": agent,
        "ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dispatch_id": row.get("dispatch_id"),
        **(excerpt_fields(payload) if prompt is None else
           {"excerpt": prompt[:NEEDS_INPUT_EXCERPT_CHARS], "excerpt_source": "prompt"}),
    }
    directory.mkdir(parents=True, exist_ok=True)
    if event == TURN_END and kind is None:
        if _debounced(directory, sid, time.time()):
            logger.info("ℹ️ chief_inbox: turn-end for %s within %ss of the last -- skipped",
                        sid, TURN_END_DEBOUNCE_SECONDS)
            return None
        if worker_is_busy(table):
            entry["busy"] = True
    # `<published_ms>-<id>.json`: the millisecond prefix keeps the unchanged v1
    # reader's name-sorted claim oldest first; the id is the suffix.
    target = directory / f"{int(now.timestamp() * 1000)}-{event_id}.json"
    # Every event shares one temp stem, so the next writer's age sweep can
    # find a hard-killed writer's orphan (each target name is unique).
    _lib.atomic_write_text(target, json.dumps(entry), temp_stem=directory / "event")
    return _after_publish(target, sid, event, final) if worker_end else target


def record_safely(payload: Dict[str, Any], event: str, default_agent: str = "claude") -> None:
    """``record`` for a hook's turn-end path: never raises, never blocks."""
    try:
        record(payload, event, default_agent)
    except Exception as exc:  # noqa: BLE001 -- advisory; a worker's Stop must never fail
        logger.info("ℹ️ chief_inbox: %s event not written (%s)", event, exc)
