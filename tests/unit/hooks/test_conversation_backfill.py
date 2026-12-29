"""Unit tests for the stored-transcript backfill CLI (fleet-config#785).

Covers the concrete acceptance criteria from #785: a Codex session with no
``.active-skill`` marker routes by transcript inference instead of falling to
``_archive``; the backfilled filename is stamped from the transcript's own
recorded start rather than the recovery run's wall clock; re-running the
backfill over an already-captured session is a no-op; and discovery is scoped
to the target project's own ``cwd`` (an unrelated project's transcript, even
sharing a store, is never captured).

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/unit/hooks/test_conversation_backfill.py`
(also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "hooks"))
import _lib  # noqa: E402
from conversation import backfill as cb  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

SID_CODEX = "01a07678-8bc3-7973-bd6e-15d708b9075b"
SID_UNRELATED = "01a07678-8d72-7112-bba9-487a6c2bc823"
SID_CLAUDE = "44444444-4444-4444-8444-444444444444"

tmp = Path(tempfile.mkdtemp(prefix="conv_backfill_"))
saved_claude_env = _lib.os.environ.get("CLAUDE_TRANSCRIPTS_DIR")
saved_codex_env = _lib.os.environ.get("CODEX_SESSIONS_DIR")
saved_copilot_env = _lib.os.environ.get("COPILOT_SESSION_STATE_DIR")
saved_agy_env = _lib.os.environ.get("ANTIGRAVITY_CLI_DIR")
try:
    root = tmp / "testproj"
    other_root = tmp / "otherproj"
    (root / ".claude" / "skills" / "demo-skill").mkdir(parents=True)
    (root / ".claude" / "skills" / "probe").mkdir(parents=True)
    other_root.mkdir(parents=True)
    copilot_root = tmp / "copilotproj"
    copilot_root.mkdir()

    claude_store = tmp / "claude-projects"
    codex_store = tmp / "codex-sessions"
    claude_store.mkdir()
    codex_store.mkdir()

    toml_path = tmp / "projects.toml"
    toml_path.write_text(
        f'[testproj]\n'
        f'cwd_prefix = "{str(root).replace(chr(92), "/")}"\n'
        f'capture = true\n'
        f'capture_harnesses = ["claude", "codex"]\n'
        f'capture_routing = "skills"\n'
        f'skills_dir = ".claude/skills"\n'
        f'conversations_dir = "conversations"\n'
        f'active_marker = ".active-skill"\n'
        f'\n[copilotproj]\n'
        f'cwd_prefix = "{str(copilot_root).replace(chr(92), "/")}"\n'
        f'capture = true\n'
        f'capture_harnesses = ["claude", "copilot"]\n'
        f'conversations_dir = "conversations"\n'
        f'\n[otherproj]\n'
        f'cwd_prefix = "{str(other_root).replace(chr(92), "/")}"\n',
        encoding="utf-8",
    )
    registry = _lib.load_registry(path=toml_path)
    project = next(p for p in registry.projects if p.name == "testproj")
    cfg = cb.capture_config_from_project(project)
    check(cfg is not None and cfg.routing == "skills", "fixture: testproj resolves to skills routing")

    _lib.os.environ["CLAUDE_TRANSCRIPTS_DIR"] = str(claude_store)
    _lib.os.environ["CODEX_SESSIONS_DIR"] = str(codex_store)
    copilot_store = tmp / "copilot-session-state"
    copilot_store.mkdir()
    _lib.os.environ["COPILOT_SESSION_STATE_DIR"] = str(copilot_store)

    # ---- a Codex rollout mentioning a known skill by path, no marker at all ----
    codex_dir = codex_store / "2026" / "08" / "01"
    codex_dir.mkdir(parents=True)
    codex_records = [
        {"type": "session_meta", "timestamp": "2026-08-01T08:59:00Z",
         "payload": {"id": SID_CODEX, "cwd": str(root), "cli_version": "0.153.4",
                     "originator": "codex_exec"}},
        {"type": "event_msg", "timestamp": "2026-08-01T09:00:00Z",
         "payload": {"type": "item_completed", "thread_id": SID_CODEX, "turn_id": "t1",
                     "item": {"type": "UserMessage", "id": "u1", "content": [
                         {"type": "text",
                          "text": "Use the demo-skill skill from .claude/skills/demo-skill/SKILL.md."}]}}},
        {"type": "event_msg", "timestamp": "2026-08-01T09:00:05Z",
         "payload": {"type": "item_completed", "thread_id": SID_CODEX, "turn_id": "t1",
                     "item": {"type": "AgentMessage", "id": "a1", "content": [
                         {"type": "text", "text": "Logged the demo entry."}]}}},
    ]
    codex_path = codex_dir / f"rollout-2026-08-01T08-59-00-{SID_CODEX}.jsonl"
    codex_path.write_text("\n".join(json.dumps(r) for r in codex_records) + "\n", encoding="utf-8")

    # An unrelated project's session, same store, must never be discovered as testproj's.
    unrelated_records = [
        {"type": "session_meta", "timestamp": "2026-08-01T08:59:00Z",
         "payload": {"id": SID_UNRELATED, "cwd": str(other_root), "cli_version": "0.153.4",
                     "originator": "codex_exec"}},
        {"type": "event_msg", "timestamp": "2026-08-01T09:00:00Z",
         "payload": {"type": "item_completed", "thread_id": SID_UNRELATED, "turn_id": "t1",
                     "item": {"type": "UserMessage", "id": "u1",
                              "content": [{"type": "text", "text": "unrelated project turn"}]}}},
        {"type": "event_msg", "timestamp": "2026-08-01T09:00:05Z",
         "payload": {"type": "item_completed", "thread_id": SID_UNRELATED, "turn_id": "t1",
                     "item": {"type": "AgentMessage", "id": "a1",
                              "content": [{"type": "text", "text": "ok"}]}}},
    ]
    (codex_dir / f"rollout-2026-08-01T08-59-01-{SID_UNRELATED}.jsonl").write_text(
        "\n".join(json.dumps(r) for r in unrelated_records) + "\n", encoding="utf-8")

    found = cb.find_codex_sources("testproj", registry)
    check(len(found) == 1 and found[0] == codex_path,
          "find_codex_sources: only the target project's rollout is discovered")

    stats = cb.backfill_project(project, cfg, registry=registry)
    check(stats == {"scanned": 1, "written": 1},
          f"backfill_project: scans and captures exactly the one owned session (got {stats})")

    demo_dir = root / ".claude" / "skills" / "demo-skill" / "conversations"
    archive_dir = root / "conversations" / "_archive"
    demo_files = list(demo_dir.glob("*.md"))
    check(len(demo_files) == 1 and not archive_dir.exists(),
          "acceptance #1: a markerless Codex session naming a known skill routes to it, not _archive")

    text = demo_files[0].read_text(encoding="utf-8")
    check(demo_files[0].name.startswith("2026-08-01-0859-"),
          f"acceptance #3: filename stamped from the session's own start, not today (got {demo_files[0].name})")
    check(cb.write_capture.__module__ == "conversation_capture", "sanity: reusing the shared writer")
    header = __import__("conversation_capture").parse_capture_header(text)
    check(header.get("agent") == "codex" and header.get("sid") == SID_CODEX,
          "backfilled capture carries the real Codex identity")
    check("Logged the demo entry." in text, "backfilled capture holds the real conversation text")

    # ---- idempotence: re-running captures nothing new, bytes unchanged ----
    before = demo_files[0].read_bytes()
    stats2 = cb.backfill_project(project, cfg, registry=registry)
    check(stats2 == {"scanned": 1, "written": 0},
          f"acceptance #4: re-running the backfill over an already-captured session is a no-op (got {stats2})")
    check(demo_files[0].read_bytes() == before, "idempotent re-run leaves the capture byte-identical")

    # ---- dry-run against an already-captured session: reports 0, writes nothing ----
    dry_stats = cb.backfill_project(project, cfg, registry=registry, dry_run=True)
    check(dry_stats == {"scanned": 1, "written": 0},
          f"dry-run against an up-to-date session reports written=0, not every scanned session (got {dry_stats})")
    check(len(list(demo_dir.glob("*.md"))) == 1, "dry-run against an up-to-date session creates no file")

    # ---- dry-run against a genuinely new session: reports it, still writes nothing ----
    # Regression for a real bug caught live against life-os: an earlier dry-run
    # skipped the dedup lookup entirely and reported every scanned session as
    # "would capture", including hundreds already captured (fleet-config#785).
    SID_CODEX_NEW = "01a07678-9999-7973-bd6e-15d708b9075c"
    new_records = [
        {"type": "session_meta", "timestamp": "2026-08-03T08:59:00Z",
         "payload": {"id": SID_CODEX_NEW, "cwd": str(root), "cli_version": "0.153.4",
                     "originator": "codex_exec"}},
        {"type": "event_msg", "timestamp": "2026-08-03T09:00:00Z",
         "payload": {"type": "item_completed", "thread_id": SID_CODEX_NEW, "turn_id": "t1",
                     "item": {"type": "UserMessage", "id": "u1",
                              "content": [{"type": "text", "text": "another unrelated turn"}]}}},
        {"type": "event_msg", "timestamp": "2026-08-03T09:00:05Z",
         "payload": {"type": "item_completed", "thread_id": SID_CODEX_NEW, "turn_id": "t1",
                     "item": {"type": "AgentMessage", "id": "a1",
                              "content": [{"type": "text", "text": "ok"}]}}},
    ]
    (codex_dir / f"rollout-2026-08-03T08-59-00-{SID_CODEX_NEW}.jsonl").write_text(
        "\n".join(json.dumps(r) for r in new_records) + "\n", encoding="utf-8")

    dry_stats_new = cb.backfill_project(project, cfg, registry=registry, dry_run=True)
    check(dry_stats_new == {"scanned": 2, "written": 1},
          f"dry-run correctly distinguishes the one genuinely new session (got {dry_stats_new})")
    check(len(list(archive_dir.glob("*.md"))) == 0, "dry-run of a new session still creates no file")

    real_stats_new = cb.backfill_project(project, cfg, registry=registry)
    check(real_stats_new == {"scanned": 2, "written": 1},
          f"the real run then actually captures exactly that one session (got {real_stats_new})")
    check(len(list(archive_dir.glob("*.md"))) == 1, "the new session lands in _archive (no skill mention)")

    # ---- a Claude transcript with no skill mention falls to _archive, as live capture would ----
    claude_dir = claude_store / "some-encoded-testproj-dir"
    claude_dir.mkdir()
    claude_records = [
        {"type": "user", "sessionId": SID_CLAUDE, "timestamp": "2026-08-02T10:00:00Z",
         "cwd": str(root), "message": {"role": "user", "content": [
             {"type": "text", "text": "just checking something, no skill involved"}]}},
        {"type": "assistant", "sessionId": SID_CLAUDE, "timestamp": "2026-08-02T10:00:02Z",
         "cwd": str(root), "message": {"role": "assistant", "content": [
             {"type": "text", "text": "sure, go ahead"}]}},
    ]
    (claude_dir / f"{SID_CLAUDE}.jsonl").write_text(
        "\n".join(json.dumps(r) for r in claude_records) + "\n", encoding="utf-8")

    found_claude = cb.find_claude_sources("testproj", registry)
    check(len(found_claude) == 1, "find_claude_sources: discovers the Claude-store transcript via CLAUDE_TRANSCRIPTS_DIR")
    claude_stats = cb.backfill_project(project, cfg, harnesses=["claude"], registry=registry)
    check(claude_stats == {"scanned": 1, "written": 1}, f"claude backfill captured the session (got {claude_stats})")

    archived = list(archive_dir.glob("*.md"))
    check(len(archived) == 2,
          "both no-skill-mention sessions (Codex and Claude) fall through to _archive")

    # ---- Copilot (#2461): session-state/<id>/{workspace.yaml,events.jsonl} ----
    def copilot_session(sid, cwd, turns, *, yaml_cwd=True):
        folder = copilot_store / sid
        folder.mkdir()
        if yaml_cwd:
            (folder / "workspace.yaml").write_text(
                f"id: {sid}\ncwd: {cwd}\nbranch: main\ncreated_at: 2026-08-04T07:00:00Z\n", encoding="utf-8")
        rows = [{"type": "session.start", "timestamp": "2026-08-04T07:00:00Z", "id": "s0", "parentId": None,
                 "data": {"sessionId": sid, "version": 1, "producer": "copilot-agent",
                          "copilotVersion": "1.0.121", "context": {"cwd": str(cwd)}}}]
        for i, (kind, text) in enumerate(turns, 1):
            rows.append({"type": kind, "timestamp": f"2026-08-04T07:00:{i:02d}Z", "id": f"e{i}",
                         "parentId": None, "data": {"content": text}})
        (folder / "events.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return folder / "events.jsonl"

    SID_COP = "5c0a1f00-0000-4000-8000-00000000c001"
    SID_COP_OTHER = "5c0a1f00-0000-4000-8000-00000000c002"
    SID_COP_NOYAML = "5c0a1f00-0000-4000-8000-00000000c003"
    turns = [("user.message", "copilot lost-hook question"), ("assistant.message", "copilot answer")]
    cop_path = copilot_session(SID_COP, copilot_root, turns)
    copilot_session(SID_COP_OTHER, other_root, turns)
    cop_noyaml = copilot_session(SID_COP_NOYAML, copilot_root / "sub", turns, yaml_cwd=False)
    # A store folder with no events.jsonl (never conversed) must not crash discovery.
    (copilot_store / "empty-folder").mkdir()

    cop_project = next(p for p in registry.projects if p.name == "copilotproj")
    cop_cfg = cb.capture_config_from_project(cop_project)
    found_cop = cb.find_copilot_sources("copilotproj", registry)
    check(sorted(found_cop) == sorted([cop_path, cop_noyaml]),
          "find_copilot_sources: workspace.yaml cwd (events.jsonl start cwd as fallback) scopes to the project")

    check(cb.backfill_project(project, cfg, harnesses=["copilot"], registry=registry)["written"] == 0,
          "a project whose registry entry lacks copilot recovers none via its default harness list")
    cop_stats = cb.backfill_project(cop_project, cop_cfg, registry=registry)
    check(cop_stats == {"scanned": 2, "written": 2},
          f"copilot backfill recovers the sessions whose hook never fired (got {cop_stats})")
    cop_files = sorted((copilot_root / "conversations").glob("*.md"))
    check(len(cop_files) == 2 and all(f.name.startswith("2026-08-04-0700-") for f in cop_files),
          "copilot capture is stamped from the session's own start")
    cop_text = cop_files[0].read_text(encoding="utf-8")
    cop_header = __import__("conversation_capture").parse_capture_header(cop_text)
    check(cop_header.get("agent") == "copilot" and "**Copilot**: copilot answer" in cop_text,
          "backfilled copilot capture carries the copilot identity and label")
    cop_before = [f.read_bytes() for f in cop_files]
    again = cb.backfill_project(cop_project, cop_cfg, registry=registry)
    check(again["written"] == 0 and [f.read_bytes() for f in cop_files] == cop_before,
          "re-running the copilot backfill is a byte-identical no-op")

    # ---- agy (#2477): brain/<id>/.../transcript_full.jsonl + a summary database ----
    agy_store = tmp / "antigravity-cli"
    _lib.os.environ["ANTIGRAVITY_CLI_DIR"] = str(agy_store)
    agy_root = tmp / "agyproj"
    agy_root.mkdir()
    toml_path.write_text(
        toml_path.read_text(encoding="utf-8")
        + f'\n[agyproj]\ncwd_prefix = "{str(agy_root).replace(chr(92), "/")}"\n'
        + 'capture = true\ncapture_harnesses = ["antigravity"]\nconversations_dir = "conversations"\n',
        encoding="utf-8",
    )
    registry = _lib.load_registry(path=toml_path)
    agy_project = next(p for p in registry.projects if p.name == "agyproj")
    agy_cfg = cb.capture_config_from_project(agy_project)

    def agy_step(index, kind, content):
        return {"step_index": index, "type": kind, "status": "DONE",
                "created_at": f"2026-08-05T07:00:{index:02d}Z", "content": content}

    def agy_conversation(cid, cwd, steps):
        logs = agy_store / "brain" / cid / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        path = logs / "transcript_full.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in steps) + "\n", encoding="utf-8")
        with contextlib.closing(sqlite3.connect(agy_store / "conversation_summaries.db")) as conn, conn:
            conn.execute("create table if not exists conversation_summaries (conversation_id text, workspace_uris text)")
            conn.execute("insert into conversation_summaries values (?, ?)", (cid, json.dumps([cwd.as_uri()])))
        return path

    steps = [
        agy_step(0, "USER_INPUT", "<USER_REQUEST>\nagy lost-hook question\n</USER_REQUEST>\n"
                                  "<ADDITIONAL_METADATA>\ninjected metadata\n</ADDITIONAL_METADATA>"),
        agy_step(1, "PLANNER_RESPONSE", None),
        agy_step(2, "GENERIC", "tool output"),
        agy_step(3, "PLANNER_RESPONSE", "agy answer"),
    ]
    agy_path = agy_conversation("agy-conv-owned", agy_root, steps)
    agy_conversation("agy-conv-other", other_root, steps)
    agy_conversation("agy-conv-subagent", agy_root,
                     [agy_step(0, "SYSTEM_MESSAGE", "brief"), agy_step(1, "PLANNER_RESPONSE", "sub answer")])

    check(cb.backfill_project(project, cfg, harnesses=["antigravity"], registry=registry)["written"] == 0,
          "an agy conversation run elsewhere is never discovered for another project")
    agy_stats = cb.backfill_project(agy_project, agy_cfg, registry=registry)
    check(agy_stats == {"scanned": 2, "written": 1},
          f"agy backfill captures the project's conversation and skips its subagent's (got {agy_stats})")
    agy_files = list((agy_root / "conversations").glob("*.md"))
    agy_text = agy_files[0].read_text(encoding="utf-8")
    agy_header = __import__("conversation_capture").parse_capture_header(agy_text)
    check(agy_header.get("agent") == "antigravity" and agy_header.get("sid") == "agy-conv-owned"
          and "**You**: agy lost-hook question" in agy_text and "**Antigravity**: agy answer" in agy_text
          and "injected metadata" not in agy_text and "tool output" not in agy_text,
          "backfilled agy capture holds only the dialogue, under the agy identity")
    check(agy_files[0].name.startswith("2026-08-05-0700-"), "agy capture is stamped from the conversation's own start")

    agy_files[0].unlink()
    check(cb.backfill_project(agy_project, agy_cfg, registry=registry)["written"] == 1
          and len(list((agy_root / "conversations").glob("*.md"))) == 1,
          "backfill recovers a deleted agy capture")
    live = cb.read_transcript(agy_path, harness="antigravity", session_id="someone-else")
    check(live.status == "parse_failure", "a hook id that disagrees with the transcript's folder writes nothing")

    (agy_store / "conversation_summaries.db").write_text("not a database", encoding="utf-8")
    broken = cb.backfill_project(agy_project, agy_cfg, registry=registry)
    check(broken == {"scanned": 0, "written": 0, "unreadable": 1},
          f"an unreadable agy store is reported as unknown, not as nothing to recover (got {broken})")

finally:
    if saved_agy_env is None:
        _lib.os.environ.pop("ANTIGRAVITY_CLI_DIR", None)
    else:
        _lib.os.environ["ANTIGRAVITY_CLI_DIR"] = saved_agy_env
    if saved_copilot_env is None:
        _lib.os.environ.pop("COPILOT_SESSION_STATE_DIR", None)
    else:
        _lib.os.environ["COPILOT_SESSION_STATE_DIR"] = saved_copilot_env
    if saved_claude_env is None:
        _lib.os.environ.pop("CLAUDE_TRANSCRIPTS_DIR", None)
    else:
        _lib.os.environ["CLAUDE_TRANSCRIPTS_DIR"] = saved_claude_env
    if saved_codex_env is None:
        _lib.os.environ.pop("CODEX_SESSIONS_DIR", None)
    else:
        _lib.os.environ["CODEX_SESSIONS_DIR"] = saved_codex_env
    remove_dir(tmp)

_h.report_and_exit("test_conversation_backfill")
