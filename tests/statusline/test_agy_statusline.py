"""Focused tests for the Antigravity status line, its context snapshot and its opt-in config merge."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "fixtures" / "agy_1_6_0"
SPEC = importlib.util.spec_from_file_location("agy_statusline", REPO / "agy_statusline.py")
assert SPEC and SPEC.loader
agy_statusline = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(agy_statusline)

sys.path.insert(0, str(REPO / "hooks"))
import lane_compact  # noqa: E402

SESSION = "9b2f6c1e-0a4d-4c55-8e21-7d3a5b8c9f10"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _plain(text: str) -> str:
    return text.replace("\x1b[0m", "").replace("\x1b[31m", "").replace("\x1b[32m", "").replace("\x1b[33m", "")


class RenderTests(unittest.TestCase):
    def test_recorded_payload_renders_context_model_and_folder(self) -> None:
        row = _plain(agy_statusline.render(_fixture("statusline_idle.json")))
        self.assertEqual(row, "6%c | Orchestrator (Neon) | src")

    def test_unknown_window_omits_the_context_segment_never_shows_zero(self) -> None:
        row = _plain(agy_statusline.render(_fixture("statusline_before_first_turn.json")))
        self.assertEqual(row, "Orchestrator (Neon) | src")

    def test_context_color_follows_the_compaction_ceiling(self) -> None:
        def ctx(pct: int) -> str:
            return agy_statusline.render({"context_window": {"used_percentage": pct, "context_window_size": 1048576}})

        self.assertIn("\x1b[32m79%c", ctx(79))
        self.assertIn("\x1b[33m80%c", ctx(80))
        self.assertIn("\x1b[31m85%c", ctx(85))

    def test_branch_is_read_from_head_including_a_linked_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "main" / ".git").mkdir(parents=True)
            (root / "main" / ".git" / "HEAD").write_text("ref: refs/heads/feat/9-x\n", encoding="utf-8")
            (root / "main" / "sub").mkdir()
            (root / "wt").mkdir()
            gitdir = root / "main" / ".git" / "worktrees" / "wt"
            gitdir.mkdir(parents=True)
            (gitdir / "HEAD").write_text("0123456789abcdef\n", encoding="utf-8")
            (root / "wt" / ".git").write_text(f"gitdir: {gitdir.as_posix()}\n", encoding="utf-8")
            self.assertEqual(agy_statusline._place({"cwd": str(root / "main" / "sub")}), "sub (feat/9-x)")
            self.assertEqual(agy_statusline._place({"cwd": str(root / "wt")}), "wt")


class SnapshotTests(unittest.TestCase):
    def test_recorded_payload_writes_the_snapshot_the_hold_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "session-context"
            path = agy_statusline.write_snapshot(_fixture("statusline_idle.json"), directory, now=1_800_000_000)
            self.assertEqual(path, directory / f"{SESSION}.json")
            written = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(written["session_id"], SESSION)
            self.assertEqual(written["context_window_size"], 1048576)
            self.assertEqual(written["model_id"], "Orchestrator (Neon)")
            self.assertAlmostEqual(written["used_percentage"], 5.84, places=2)
            self.assertEqual(written["captured_at"], "2027-01-15T08:00:00Z")

    def test_lane_compact_reads_what_the_statusline_wrote(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("CLAUDE_HOOKS_STATE_DIR")
            os.environ["CLAUDE_HOOKS_STATE_DIR"] = tmp
            try:
                agy_statusline.write_snapshot(_fixture("statusline_idle.json"))
                snapshot, why = lane_compact.read_snapshot(SESSION, time.time())
            finally:
                if old is None:
                    os.environ.pop("CLAUDE_HOOKS_STATE_DIR")
                else:
                    os.environ["CLAUDE_HOOKS_STATE_DIR"] = old
        self.assertEqual(why, "")
        self.assertEqual(snapshot, {"percent": 6, "model": "Orchestrator (Neon)", "window": 1048576})

    def test_a_later_render_updates_the_same_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            payload = _fixture("statusline_idle.json")
            agy_statusline.write_snapshot(payload, directory)
            payload["context_window"]["used_percentage"] = 41.5
            agy_statusline.write_snapshot(payload, directory)
            self.assertEqual([p.name for p in directory.iterdir()], [f"{SESSION}.json"])
            self.assertEqual(json.loads((directory / f"{SESSION}.json").read_text(encoding="utf-8"))["used_percentage"], 41.5)

    def test_no_conversation_yet_or_a_hostile_id_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self.assertIsNone(agy_statusline.write_snapshot(_fixture("statusline_before_first_turn.json"), directory))
            for bad in ("../evil", "a/b", "x" * 200, 7):
                self.assertIsNone(agy_statusline.write_snapshot({"session_id": bad}, directory))
            self.assertEqual(list(directory.iterdir()), [])

    def test_unknown_window_is_stored_as_not_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            payload = dict(_fixture("statusline_before_first_turn.json"), session_id=SESSION)
            path = agy_statusline.write_snapshot(payload, Path(tmp))
            written = json.loads(path.read_text(encoding="utf-8"))
        self.assertIsNone(written["used_percentage"])
        self.assertIsNone(written["context_window_size"])

    def test_snapshots_older_than_three_days_expire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            stale = directory / "old-session.json"
            stale.write_text("{}", encoding="utf-8")
            os.utime(stale, (1_000, 1_000))
            agy_statusline.write_snapshot(_fixture("statusline_idle.json"), directory, now=1_000 + 4 * 24 * 3600)
            self.assertFalse(stale.exists())
            self.assertTrue((directory / f"{SESSION}.json").exists())


class MergeTests(unittest.TestCase):
    COMMAND = "C:/py/python.exe E:/fleet/agy_statusline.py"

    def test_adds_one_key_and_keeps_the_rest(self) -> None:
        original = json.dumps({"model": "Orchestrator (Neon)", "trustedWorkspaces": ["E:\\a"]}, indent=2)
        updated, state = agy_statusline.merge_status_line(original, self.COMMAND)
        self.assertEqual(state, "added")
        data = json.loads(updated)
        self.assertEqual(data["statusLine"], {"type": "command", "command": self.COMMAND})
        self.assertEqual(data["trustedWorkspaces"], ["E:\\a"])
        self.assertEqual(list(data)[:2], ["model", "trustedWorkspaces"])

    def test_an_empty_file_gets_just_the_row_and_a_rerun_is_unchanged(self) -> None:
        once, state = agy_statusline.merge_status_line("", self.COMMAND)
        self.assertEqual(state, "added")
        self.assertEqual(agy_statusline.merge_status_line(once, self.COMMAND), (once, "unchanged"))

    def test_crlf_survives(self) -> None:
        updated, _ = agy_statusline.merge_status_line('{\r\n  "model": "x"\r\n}\r\n', self.COMMAND)
        self.assertNotIn("\n", updated.replace("\r\n", ""))
        self.assertTrue(updated.endswith("\r\n"))

    def test_a_users_own_row_is_left_alone(self) -> None:
        for row in ({"type": "command", "command": "mine.sh"}, {"type": "command", "enabled": False}):
            original = json.dumps({"statusLine": row})
            self.assertEqual(agy_statusline.merge_status_line(original, self.COMMAND), (original, "kept-user-row"))

    def test_invalid_json_is_refused(self) -> None:
        for broken in ("{", "[]"):
            with self.assertRaises(agy_statusline.ConfigError):
                agy_statusline.merge_status_line(broken, self.COMMAND)

    def test_cli_check_then_apply_then_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "settings.json"
            config.write_text('{\n  "model": "x"\n}', encoding="utf-8")

            def run(flag: str) -> str:
                return subprocess.run(
                    [sys.executable, str(REPO / "agy_statusline.py"), flag, "--config", str(config)],
                    capture_output=True, text=True, check=True,
                ).stdout

            self.assertIn("status=update-needed", run("--check"))
            self.assertNotIn("statusLine", config.read_text(encoding="utf-8"))
            self.assertIn("status=added", run("--apply"))
            self.assertIn("status=unchanged", run("--check"))
            self.assertEqual(json.loads(config.read_text(encoding="utf-8"))["model"], "x")

    def test_missing_agy_folder_is_reported_not_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "absent" / "settings.json"
            out = subprocess.run(
                [sys.executable, str(REPO / "agy_statusline.py"), "--apply", "--config", str(config)],
                capture_output=True, text=True, check=True,
            ).stdout
            self.assertIn("status=agy-not-installed", out)
            self.assertFalse(config.parent.exists())


class CliTests(unittest.TestCase):
    def test_render_cli_prints_the_row_and_writes_the_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, CLAUDE_HOOKS_STATE_DIR=tmp, PYTHONUTF8="1")
            payload = (FIXTURES / "statusline_idle.json").read_bytes()
            out = subprocess.run(
                [sys.executable, str(REPO / "agy_statusline.py")], input=payload,
                capture_output=True, env=env, check=True,
            ).stdout.decode("utf-8")
            self.assertEqual(_plain(out), "6%c | Orchestrator (Neon) | src\n")
            self.assertTrue((Path(tmp) / "session-context" / f"{SESSION}.json").is_file())

    def test_garbage_stdin_still_prints_an_empty_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, CLAUDE_HOOKS_STATE_DIR=tmp, PYTHONUTF8="1")
            out = subprocess.run(
                [sys.executable, str(REPO / "agy_statusline.py")], input=b"not json",
                capture_output=True, env=env, check=True,
            ).stdout
            self.assertEqual(out, b"\n")

    def test_installer_reports_always_and_applies_on_the_switch(self) -> None:
        installer = (REPO / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("[switch]$ConfigureAgyStatusline", installer)
        self.assertIn("$ConfigureGrokStatusline -or $ConfigureAgyStatusline -or", installer)
        self.assertIn("$psArgs += '-ConfigureAgyStatusline'", installer)
        self.assertIn("(Join-Path $RepoRoot 'agy_statusline.py') --apply", installer)
        self.assertIn("(Join-Path $RepoRoot 'agy_statusline.py') --check", installer)


if __name__ == "__main__":
    unittest.main()
