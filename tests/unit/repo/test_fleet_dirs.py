"""Unit tests for skills/_lib/fleet_core/fleet_dirs.py, the one way this repo's Python finds the fleet root.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/repo/test_fleet_dirs.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from fleet_core import fleet_dirs  # noqa: E402

VARIABLES = ("FLEET_HOME", "FLEET_ROOT", "FLEET_CONFIG_HOME")
# A checkout's own parent taken as the fleet root, by name or by counting folders up from the file.
_PARENT_GUESS = re.compile(r"\b(?:_?REPO(?:_ROOT)?|_HOST_REPO)\.parent\b|\.parents\[\d\]\.parent\b")
_LITERAL_GUESS = re.compile(r"^[A-Za-z]:[/\\]+automation(?:[/\\]+project-scaffolding)?[/\\]*$")


def _guesses(path: Path) -> list[str]:
    """Each fleet-root guess in one module: `Path` arithmetic, a drive literal, or a climb past the repo."""
    text = path.read_text(encoding="utf-8")
    depth = len(path.relative_to(REPO).parts) - 1
    found = [m.group() for line in text.splitlines() for m in _PARENT_GUESS.finditer(line.split("#")[0])]
    found += [f"parents[{n}]" for n in re.findall(r"Path\(__file__\)\.resolve\(\)\.parents\[(\d)\]", text)
              if int(n) > depth]
    found += [node.value for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Constant)
              and isinstance(node.value, str) and _LITERAL_GUESS.match(node.value)]
    return found


class FleetDirsTests(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name).resolve()
        clean = {k: v for k, v in os.environ.items() if k not in VARIABLES}
        patcher = mock.patch.dict(os.environ, {**clean, "FLEET_HOME": str(self.tmp / "home")}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _write_answer(self, root: Path, config: Path) -> None:
        (self.tmp / "home").mkdir()
        (self.tmp / "home" / "fleet.toml").write_text(
            f"version = 1\nfleet_root = {json.dumps(str(root))}\nconfig_home = {json.dumps(str(config))}\n",
            encoding="utf-8")

    def test_a_scratch_home_answers_for_the_root_a_repo_and_every_field(self) -> None:
        root = self.tmp / "other root"
        config = root / "renamed-config"
        for rel in (".venv/Scripts/python.exe", ".venv/bin/python"):
            (config / rel).parent.mkdir(parents=True)
            (config / rel).write_text("", encoding="utf-8")
        self._write_answer(root, config)
        self.assertEqual(fleet_dirs.fleet_root(), root)
        self.assertEqual(fleet_dirs.repo_dir("renamed-config"), config)
        self.assertEqual([r.name for r in fleet_dirs._resolver().report(["renamed-config"]) if not r.known], [])

    def test_without_an_answer_the_marker_above_this_checkout_decides(self) -> None:
        self.assertEqual(fleet_dirs.fleet_root(), REPO.parent)

    def test_an_unusable_answer_falls_back_to_the_old_path_and_says_so(self) -> None:
        with mock.patch.dict(os.environ, {"FLEET_ROOT": "not/absolute"}), \
                self.assertLogs(fleet_dirs.log, "WARNING") as seen:
            self.assertEqual(fleet_dirs.fleet_root(), fleet_dirs.LEGACY_ROOT)
        self.assertIn("$FLEET_ROOT is not an absolute path", seen.output[0])

    def test_a_repo_missing_from_the_root_is_looked_up_under_the_old_path(self) -> None:
        root, legacy = self.tmp / "root", self.tmp / "legacy"
        root.mkdir()
        (legacy / "app").mkdir(parents=True)
        with mock.patch.dict(os.environ, {"FLEET_ROOT": str(root)}), \
                mock.patch.object(fleet_dirs, "LEGACY_ROOT", legacy):
            self.assertEqual(fleet_dirs.repo_dir("app"), legacy / "app")
            self.assertEqual(fleet_dirs.repo_dir("nowhere"), root / "nowhere")

    def test_another_apps_src_package_does_not_shadow_the_resolver(self) -> None:
        with mock.patch.dict(sys.modules, {"src": mock.Mock(__path__=[str(self.tmp)])}):
            sys.modules.pop(fleet_dirs._MODULE_NAME, None)
            self.assertEqual(fleet_dirs.fleet_root(), REPO.parent)

    def test_no_module_guesses_the_fleet_root_itself(self) -> None:
        allowed = Path(fleet_dirs.__file__).resolve()
        modules = [p for tier in ("hooks", "skills", ".claude/skills", "scripts") for p in (REPO / tier).rglob("*.py")
                   if p.resolve() != allowed and not {"state", "__pycache__"} & set(p.relative_to(REPO).parts)]
        self.assertGreater(len(modules), 100)
        guesses = {p.relative_to(REPO).as_posix(): found for p in modules if (found := _guesses(p))}
        self.assertEqual(guesses, {}, "ask fleet_core.fleet_dirs instead")


if __name__ == "__main__":
    unittest.main()
