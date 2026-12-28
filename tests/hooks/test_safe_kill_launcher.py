"""Tests for `safe_kill_guard`'s launcher rule: no agent kill reaches app-launcher or a session host.

Every table here is made up; nothing is started, listed or stopped. The first
table is the shape that took the launcher down: a sweep root hours old, a
launcher tray started later whose own parent has exited, and a fresh sweep child
that was given that parent's id.

Run: E:/automation/fleet-config/.venv/Scripts/python.exe tests/hooks/test_safe_kill_launcher.py
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Optional, Tuple
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "hooks"))
import safe_kill_guard as guard  # noqa: E402
from safe_kill import process_table  # noqa: E402
from safe_kill.process_table import Proc  # noqa: E402

LAUNCHER = "D:\\apps\\app-launcher"
VENV_PY = LAUNCHER + "\\.venv\\Scripts\\pythonw.exe"
WORKTREE_PY = LAUNCHER + "-wt-12\\.venv\\Scripts\\python.exe"
BASE_PY = "D:\\python\\pythonw.exe"

ROOT, SHIM, MIDDLE, WALKER, BROWSER = 1000, 1004, 1008, 1012, 1016
TRAY, WEBAPP, TUNNEL = 2000, 2004, 2008
HOST, TEST_HOST, WORKTREE_SERVER, REAL_PARENT, OPAQUE = 3000, 3004, 3008, 4000, 5000


def _table(*procs: Proc) -> process_table.Table:
    return {proc.pid: proc for proc in procs}


TABLE = _table(
    Proc(ROOT, 1, "python.exe", 100, BASE_PY, "python sweep.py"),
    Proc(SHIM, ROOT, "python.exe", 500, BASE_PY, "python -m sweep"),
    Proc(MIDDLE, SHIM, "python.exe", 510, BASE_PY, "python walk.py"),   # holds a reused id
    Proc(WALKER, MIDDLE, "python.exe", 511, BASE_PY, "python walk.py"),
    Proc(BROWSER, WALKER, "chrome.exe", 520, "D:\\chrome.exe", "chrome"),
    Proc(TRAY, MIDDLE, "pythonw.exe", 400, VENV_PY, f"{VENV_PY} scripts\\launcher.py tray"),
    # The base interpreter a venv launcher starts: only its command line names the venv.
    Proc(WEBAPP, TRAY, "pythonw.exe", 401, BASE_PY, f'"{VENV_PY}" -m hypercorn'),
    Proc(TUNNEL, TRAY, "cloudflared.exe", 402, "D:\\cloudflared.exe", "cloudflared tunnel"),
    Proc(HOST, 1, "pythonw.exe", 50, BASE_PY, "python scripts\\launcher.py session-host --port 8446"),
    Proc(TEST_HOST, 1, "python.exe", 600, BASE_PY, "python scripts/launcher.py session-host --port 51115"),
    # A worktree's `.venv` is a junction, so Windows reports the primary's image path.
    Proc(WORKTREE_SERVER, 1, "python.exe", 600, VENV_PY, f"{WORKTREE_PY} -m hypercorn"),
    Proc(REAL_PARENT, 1, "python.exe", 300, BASE_PY, "python x.py"),
    Proc(4004, REAL_PARENT, "pythonw.exe", 350, VENV_PY, f"{VENV_PY} scripts\\launcher.py tray"),
    Proc(OPAQUE, 1, "svchost.exe", None),
)
SWEEP = {ROOT, SHIM, MIDDLE, WALKER, BROWSER}

INCIDENT = """python - <<'E'
import psutil
roots = [p for p in psutil.process_iter() if 'sweep.py' in ' '.join(p.cmdline())]
kids = {k.pid: k for r in roots for k in r.children(recursive=True)}
for k in kids.values():
    k.kill()
E"""


class _GuardCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="safe_kill_launcher_")
        self.addCleanup(folder.cleanup)
        registry = Path(folder.name) / "projects.toml"
        registry.write_text(
            "[app-launcher]\ncwd_prefix = 'D:/apps/app-launcher'\nwebapp_port = 8445\n"
            "[global]\nnever_kill_ports = [8446]\n", encoding="utf-8")
        env = patch.dict(os.environ, {"CLAUDE_HOOKS_PROJECTS_TOML": str(registry), "FLEET_SCHEDULED_RUN": ""})
        env.start()
        self.addCleanup(env.stop)

    def verdict(self, command: str, tool: str = "PowerShell",
                failure: Optional[OSError] = None) -> Tuple[int, str]:
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": command}}
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode("utf-8")), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with patch.object(process_table, "read_table", side_effect=failure, return_value=TABLE), \
                patch.object(sys, "stdin", stdin), redirect_stdout(out), redirect_stderr(err), \
                self.assertRaises(SystemExit) as stop:
            guard.main()
        return stop.exception.code or 0, out.getvalue() + err.getvalue()

    def assert_refused(self, command: str, tool: str, *pids: int) -> None:
        code, text = self.verdict(command, tool)
        self.assertEqual(code, 2, command)
        for pid in pids:
            self.assertIn(f"{pid} (", text, command)


class TestTreeWalk(unittest.TestCase):
    def test_a_child_older_than_the_holder_of_its_parent_id_is_a_stranger(self) -> None:
        self.assertEqual(process_table.descendants(TABLE, ROOT), SWEEP)

    def test_the_walk_never_climbs_above_its_root_and_ends_on_a_cycle(self) -> None:
        self.assertEqual(process_table.descendants(TABLE, WALKER), {WALKER, BROWSER})
        loop = _table(Proc(7, 9, "a.exe", 5), Proc(9, 7, "b.exe", 5))
        self.assertEqual(process_table.descendants(loop, 7), {7, 9})
        self.assertEqual(process_table.descendants(TABLE, 999999), set())


class TestLauncherRule(_GuardCase):
    def test_the_incident_command_is_refused(self) -> None:
        code, text = self.verdict(INCIDENT, "Bash")
        self.assertEqual(code, 2)
        self.assertIn("children(recursive=True)", text)
        self.assertIn("taskkill /T", text)

    def test_a_kill_that_reaches_a_protected_process_names_it(self) -> None:
        for tool, command, pids in [
            ("PowerShell", f"taskkill /T /F /PID {REAL_PARENT}", (4004,)),
            ("Bash", f"taskkill //F //T //PID {REAL_PARENT}", (4004,)),
            ("Bash", f"for p in {ROOT} {REAL_PARENT}; do taskkill //T //F //PID $p; done", (4004,)),
            ("PowerShell", f"taskkill /PID {WEBAPP} /F", (WEBAPP,)),
            ("PowerShell", f"Stop-Process -Id {ROOT},{TRAY} -Force", (TRAY,)),
            ("PowerShell", f"kill {HOST}", (HOST,)),
            ("Bash", f"kill -W {HOST}", (HOST,)),
            ("PowerShell", f"foreach ($p in {ROOT},{TRAY}) {{ Stop-Process -Id $p -Force }}", (TRAY,)),
            ("PowerShell", f"Get-Process -Id {TRAY} | Stop-Process", (TRAY,)),
            ("PowerShell", f"(Get-Process -Id {TRAY}).Kill()", (TRAY,)),
            ("Bash", f'python -c "import psutil; psutil.Process({TRAY}).kill()"', (TRAY,)),
            # This filter matches the remembered id alone, so the stranger is in reach.
            ("PowerShell", f"Get-CimInstance Win32_Process -Filter 'ParentProcessId={MIDDLE}' "
                           "| % { Stop-Process -Id $_.ProcessId }", (TRAY,)),
        ]:
            with self.subTest(command=command):
                self.assert_refused(command, tool, *pids)

    def test_a_parent_id_walk_over_a_variable_is_refused(self) -> None:
        code, text = self.verdict(
            "function K($id) { Get-CimInstance Win32_Process | ? { $_.ParentProcessId -eq $id } "
            "| % { K $_.ProcessId }; Stop-Process -Id $id }")
        self.assertEqual(code, 2)
        self.assertIn("ParentProcessId", text)

    def test_killing_your_own_processes_still_works(self) -> None:
        for tool, command in [
            ("PowerShell", f"taskkill /T /F /PID {ROOT}"),   # the stale child is not in this tree
            ("Bash", f"taskkill //T //F //PID {ROOT}"),
            ("PowerShell", f"Stop-Process -Id {SHIM},{WALKER} -Force"),
            ("PowerShell", f"Get-CimInstance Win32_Process -Filter 'ParentProcessId={WALKER}' "
                           "| % { Stop-Process -Id $_.ProcessId }"),
            ("PowerShell", f"Stop-Process -Id {WORKTREE_SERVER}"),
            ("PowerShell", f"Stop-Process -Id {TEST_HOST}"),
            ("PowerShell", "$p = Start-Process x -PassThru; Stop-Process -Id $p.Id"),
            ("Bash", f"kill {TRAY}"),   # an MSYS pid, not this Windows process
            ("Bash", "python - <<'E'\nimport psutil\nfor k in psutil.Process(5).children(): k.kill()\nE"),
            ("Bash", "python - <<'E'\nimport psutil\nprint(psutil.Process(5).children(recursive=True))\nE"),
            ("Bash", "python - <<'E'\nopen('t', 'w').write('p.children(recursive=True)[0].kill()')\nE"),
            ("PowerShell", f"Get-CimInstance Win32_Process | select ParentProcessId; Stop-Process -Id {ROOT}"),
            ("PowerShell", f"Stop-Process -Id $p; Start-Sleep {OPAQUE}"),
            ("PowerShell", f"Get-Process -Id {TRAY}"),
        ]:
            with self.subTest(command=command):
                self.assertEqual(self.verdict(command, tool), (0, ""))

    def test_an_unreadable_process_table_is_reported_as_not_confirmed(self) -> None:
        code, text = self.verdict(f"Stop-Process -Id {ROOT}", failure=OSError("no snapshot"))
        self.assertEqual(code, 0)
        self.assertIn("NOT CONFIRMED", text)

    def test_a_target_windows_will_not_describe_is_reported_as_not_confirmed(self) -> None:
        code, text = self.verdict(f"Stop-Process -Id {OPAQUE}")
        self.assertEqual(code, 0)
        self.assertIn("NOT CONFIRMED", text)

    def test_the_launcher_port_is_refused_and_another_is_not(self) -> None:
        kill = "Get-NetTCPConnection -LocalPort {} | % {{ Stop-Process -Id $_.OwningProcess }}"
        self.assertEqual(self.verdict(kill.format(8445))[0], 2)
        self.assertEqual(self.verdict(kill.format(8455))[0], 0)


@unittest.skipUnless(sys.platform == "win32", "reads the Windows process table")
class TestLiveTable(unittest.TestCase):
    def test_this_process_is_read_with_its_parent_start_time_and_command_line(self) -> None:
        table = process_table.read_table()
        me = table[os.getpid()]
        self.assertEqual(me.ppid, os.getppid())
        self.assertGreater(me.created or 0, 0)
        self.assertTrue(me.exe and me.cmdline)


if __name__ == "__main__":
    unittest.main()
