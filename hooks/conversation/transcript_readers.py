"""Native transcript readers; hook-envelope normalization remains in _lib.

Readers return ordered conversational text, never model context/tool output.
Unknown readers and damaged sources cannot silently become successful captures.
See docs/agents/conversation-capture.md for the versioned reader/lineage contract.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from _lib import split_jsonl


@dataclass(frozen=True)
class Transcript:
    status: str  # ok | unavailable | unsupported | parse_failure
    harness: str = ""
    session_id: str = ""
    parent_session_id: str = ""
    source_format: str = ""
    source_version: str = ""
    messages: list[tuple[str, str]] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)
    detail: str = ""


def native_id(value: object) -> str:
    """Keep opaque native IDs safe in metadata and native resume commands."""
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,199}", value) else ""


def _normalize_newlines(text: str) -> str:
    """CRLF/CR -> LF, so a Windows-stored rollout renders identically to a LF one.

    Applied at the reader boundary so every consumer (capture, index, search)
    sees the same line endings regardless of which harness or OS wrote the
    stored transcript.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


def text_content(content: object) -> str:
    """Text blocks only; tool, image and reasoning blocks are not conversation."""
    if isinstance(content, str):
        return _normalize_newlines(content)
    if not isinstance(content, list):
        return ""
    joined = "\n".join(
        block["text"] for block in content
        if isinstance(block, dict) and block.get("type") in {"text", "Text", "input_text", "output_text"}
        and isinstance(block.get("text"), str)
    )
    return _normalize_newlines(joined)


def read_transcript(path: Path, *, harness: Optional[str] = None, session_id: str = "") -> Transcript:
    """Read one stored native JSONL source. Reject partial reads before any write.

    Native append order is chronological (not wall-clock sorting, which would
    move replayed/forked turns). Codex event mirrors are deliberately ignored.
    No scanning of other sessions, SQLite mutation or content-based lineage.
    """
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return Transcript("unavailable", detail=type(exc).__name__)
    except UnicodeError:
        return Transcript("parse_failure", detail="invalid UTF-8")
    entries = []
    for number, line in enumerate(split_jsonl(raw), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            return Transcript("parse_failure", detail=f"invalid JSON at line {number}")
        if not isinstance(entry, dict):
            return Transcript("parse_failure", detail=f"non-object at line {number}")
        entries.append(entry)
    if not entries:
        return Transcript("unavailable", detail="empty source")
    if harness and harness not in {"claude", "codex", "copilot", "antigravity"}:
        return Transcript("unsupported", harness=harness, detail="reader not implemented")
    is_codex = any(e.get("type") == "session_meta" for e in entries)
    is_claude = any(e.get("type") in {"user", "assistant"} and "sessionId" in e for e in entries)
    # Copilot's Stop payload is Claude-shaped and carries no harness hint, so its
    # own ``session.start`` event is what identifies the source.
    is_copilot = any(e.get("type") == "session.start" for e in entries)
    is_agy = any(e.get("type") in _AGY_ROLES and "step_index" in e for e in entries)
    detected = ("codex" if is_codex else "claude" if is_claude else "copilot" if is_copilot
                else "antigravity" if is_agy else "")
    if harness and detected and harness != detected:
        return Transcript("parse_failure", detail="harness/source identity conflict")
    selected = harness or detected
    try:
        if selected == "codex":
            return _read_codex(entries, session_id)
        if selected == "claude":
            return _read_claude(entries, session_id)
        if selected == "copilot":
            return _read_copilot(entries, session_id)
        if selected == "antigravity":
            return _read_antigravity(entries, path, session_id)
    except (TypeError, ValueError, KeyError):
        return Transcript("parse_failure", detail="invalid native record shape")
    return Transcript("unsupported", detail="unrecognized stored transcript format")


def _read_claude(entries: list[dict], session_id: str) -> Transcript:
    messages = []
    ids = set()
    for entry in entries:
        if entry.get("type") not in {"user", "assistant"}:
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            return Transcript("parse_failure", detail="invalid Claude message")
        sid = native_id(entry.get("sessionId"))
        if sid:
            ids.add(sid)
        text = text_content(message.get("content")).strip()
        if text:
            messages.append((entry["type"], text))
    sid = native_id(session_id)
    if len(ids) > 1 or (sid and ids and sid not in ids):
        return Transcript("parse_failure", detail="ambiguous Claude session identity")
    sid = sid or next(iter(ids), "")
    return Transcript("ok", "claude", sid, source_format="claude-jsonl-v1",
                      messages=messages, entries=entries)


def _read_codex(entries: list[dict], session_id: str) -> Transcript:
    metas = [e.get("payload") for e in entries if e.get("type") == "session_meta"]
    if not metas or not all(isinstance(m, dict) for m in metas):
        return Transcript("unsupported", detail="missing Codex session_meta (stream JSON is not a rollout)")
    ids = {native_id(m.get("id")) for m in metas}
    parents = {native_id(m.get("forked_from_id")) for m in metas}
    if len(ids) != 1 or len(parents) != 1:
        return Transcript("parse_failure", detail="ambiguous Codex session metadata")
    sid = ids.pop()
    if session_id and native_id(session_id) != sid:
        return Transcript("parse_failure", detail="hook/rollout session identity conflict")
    parent = parents.pop()
    messages = []
    seen = set()
    events = [e.get("payload") for e in entries if e.get("type") == "event_msg"]
    if any(not isinstance(e, dict) for e in events):
        return Transcript("parse_failure", detail="invalid Codex event")
    # Two explicitly supported generations; never read response_item mirrors
    # (which also contain injected instructions masquerading as user messages).
    modern = any(e.get("type") == "item_completed" for e in events)
    if modern and any(e.get("type") in {"user_message", "agent_message"} for e in events):
        return Transcript("unsupported", detail="mixed Codex event generations require a reader upgrade")
    for event in events:
        role, text = "", ""
        if modern and event.get("type") == "item_completed":
            item = event.get("item")
            if not isinstance(item, dict):
                return Transcript("parse_failure", detail="invalid completed Codex item")
            role = {"UserMessage": "user", "AgentMessage": "assistant"}.get(item.get("type"), "")
            if not role:
                continue
            # If copied parent events are present, their thread_id describes
            # that turn, not the current resume identity from session_meta.
            key = (event.get("thread_id"), event.get("turn_id"), item.get("id"))
            if item.get("id") and key in seen:
                continue
            seen.add(key)
            text = text_content(item.get("content"))
        elif not modern:
            role = {"user_message": "user", "agent_message": "assistant"}.get(event.get("type"), "")
            text = event.get("message", "")
        if role:
            if not isinstance(text, str) or not text.strip():
                return Transcript("parse_failure", detail="missing Codex conversational text")
            messages.append((role, text.strip()))
    if not messages:
        return Transcript("unsupported", detail="no supported Codex conversational events")
    return Transcript("ok", "codex", sid, parent, "codex-rollout-events-v1",
                      str(metas[-1].get("cli_version") or ""), messages, entries)


# The one ``session.start`` generation this reader was written against
# (Copilot CLI 1.0.121). The store is not a documented contract, so any other
# generation is reported ``unsupported`` for a reader upgrade, never half-read.
_COPILOT_START = {"version": 1, "producer": "copilot-agent"}


def _read_copilot(entries: list[dict], session_id: str) -> Transcript:
    starts = [e.get("data") for e in entries if e.get("type") == "session.start"]
    if not starts:
        return Transcript("unsupported", detail="missing Copilot session.start")
    if len(starts) > 1 or not isinstance(starts[0], dict):
        return Transcript("parse_failure", detail="ambiguous Copilot session metadata")
    start = starts[0]
    if any(start.get(key) != value for key, value in _COPILOT_START.items()):
        return Transcript("unsupported", detail="unrecognized Copilot session.start generation")
    sid = native_id(start.get("sessionId"))
    if not sid:
        return Transcript("parse_failure", detail="invalid Copilot session id")
    if session_id and native_id(session_id) != sid:
        return Transcript("parse_failure", detail="hook/store session identity conflict")
    messages = []
    seen_roles = set()
    for entry in entries:
        role = {"user.message": "user", "assistant.message": "assistant"}.get(entry.get("type"), "")
        # A subagent's turns carry a top-level ``agentId``: its prompt is the
        # parent's instruction and its answers are tool-internal, not the dialogue.
        if not role or entry.get("agentId"):
            continue
        data = entry.get("data")
        content = data.get("content") if isinstance(data, dict) else None
        if not isinstance(content, str):
            return Transcript("unsupported", detail="Copilot message without text content")
        seen_roles.add(role)
        # ``transformedContent`` is skipped on purpose: it holds injected skill
        # and context text. An empty ``content`` is a tool-only assistant turn.
        text = _normalize_newlines(content).strip()
        if text:
            messages.append((role, text))
    # One role's events renamed would leave the other's turns looking like a
    # whole conversation; a real session that was answered has both.
    if not messages or seen_roles != {"user", "assistant"}:
        return Transcript("unsupported", detail="no supported Copilot conversational events")
    return Transcript("ok", "copilot", sid, source_format="copilot-events-v1",
                      source_version=str(start.get("copilotVersion") or ""), messages=messages, entries=entries)


# agy's ``transcript_full.jsonl`` step types that are conversation; every other
# step is a tool result, a system message or injected context.
_AGY_ROLES = {"USER_INPUT": "user", "PLANNER_RESPONSE": "assistant"}
# agy wraps the typed text beside injected metadata and settings blocks.
_AGY_REQUEST_RE = re.compile(r"<USER_REQUEST>\n?(.*?)\n?</USER_REQUEST>", re.DOTALL)


def antigravity_conversation_id(path: Path) -> str:
    """The id from ``brain/<id>/.system_generated/logs/<file>``; no record carries it."""
    if len(path.parents) < 3 or path.parents[1].name != ".system_generated":
        return ""
    return native_id(path.parents[2].name)


def _read_antigravity(entries: list[dict], path: Path, session_id: str) -> Transcript:
    stored = antigravity_conversation_id(path)
    given = native_id(session_id)
    if session_id and stored and given != stored:
        return Transcript("parse_failure", detail="hook/store session identity conflict")
    sid = stored or given
    if not sid:
        return Transcript("parse_failure", detail="no agy conversation id")
    messages = []
    seen_roles = set()
    for entry in entries:
        role = _AGY_ROLES.get(entry.get("type"), "")
        content = entry.get("content")
        # A tool-call-only reply step carries no content.
        if not role or content is None:
            continue
        if not isinstance(content, str):
            return Transcript("unsupported", detail="agy message without text content")
        if role == "user":
            request = _AGY_REQUEST_RE.search(_normalize_newlines(content))
            if not request:
                return Transcript("unsupported", detail="agy user input without USER_REQUEST")
            content = request.group(1)
        seen_roles.add(role)
        text = _normalize_newlines(content).strip()
        if text:
            messages.append((role, text))
    # A subagent conversation opens on a system message, never a user input.
    if not messages or seen_roles != {"user", "assistant"}:
        return Transcript("unsupported", detail="no supported agy conversational events")
    # agy stamps ``created_at``; consumers read ``timestamp``.
    stamped = [{**e, "timestamp": e.get("created_at")} for e in entries]
    return Transcript("ok", "antigravity", sid, source_format="agy-transcript-v1",
                      messages=messages, entries=stamped)
