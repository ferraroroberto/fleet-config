"""install.ps1 writes the fleet-paths answer to ~/.fleet and uninstall.ps1 removes only that.

Every case runs a real copy of the two scripts from a throwaway checkout against a scratch home
(`-HomeRoot`), with a PATH that holds no agent CLI, and compares the real harness homes' install
targets before and after, so a stray write to the real home fails the case. Windows only: the
installer is PowerShell and the three links are NTFS junctions.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "skills/_lib"))
import scoped_discovery as sd
from no_window import NO_WINDOW

WINDOWS = sys.platform == "win32"
SYSTEM = Path(os.environ.get("SystemRoot", r"C:\Windows"))
POWERSHELL = str(SYSTEM / "System32/WindowsPowerShell/v1.0/powershell.exe")
# No agent CLI on PATH: agy and copilot keep a home of their own that a scratch run cannot redirect.
BARE_PATH = os.pathsep.join(str(p) for p in (SYSTEM / "System32", SYSTEM, SYSTEM / "System32/WindowsPowerShell/v1.0"))

# The real-home paths install.ps1 and uninstall.ps1 can write, relative to the home folder.
REAL_TARGETS = (
    ".claude/hooks", ".claude/skills", ".claude/tray", ".claude/statusline-command.ps1", ".claude/CLAUDE.md",
    ".claude/design.md", ".claude/design.dark.md", ".claude/design.web.md", ".claude/.fleet-config-installed.json",
    ".agents/skills", ".codex/hooks", ".codex/AGENTS.md", ".codex/hooks.json", ".pi/agent/AGENTS.md",
    ".pi/agent/extensions", ".copilot/copilot-instructions.md", ".copilot/skills",
    ".copilot/hooks/fleet-context-filter.json", ".gemini/GEMINI.md", ".gemini/AGENTS.md",
    ".fleet", ".fleet/fleet.toml", ".fleet/config", ".fleet/venv", ".fleet/root",
    "Documents/PowerShell/Microsoft.PowerShell_profile.ps1",
    "Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1",
)


def junction(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def real_home_state() -> dict[str, tuple | None]:
    """What the real home holds at each install target: existence, kind, size, mtime, link target."""
    state: dict[str, tuple | None] = {}
    for rel in REAL_TARGETS:
        path = Path.home() / rel  # host-identity-exempt: the case proves a scratch run never wrote the real home
        try:
            st = path.lstat()
        except OSError:
            state[rel] = None
            continue
        link = os.readlink(path) if (path.is_symlink() or path.is_junction()) else None
        state[rel] = (st.st_size, st.st_mtime_ns, link)
    return state


def is_elevated() -> bool:
    import ctypes
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


@unittest.skipUnless(WINDOWS and Path(POWERSHELL).exists(), "Windows PowerShell installer")
class InstallFleetPathsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="fleet-home-test-")
        self.base = Path(self._td.name).resolve()
        self.addCleanup(self._cleanup)
        self.root = self.base / "repos"
        self.repo = self.root / "config"
        self.scratch = self.base / "scratch"
        self.scratch.mkdir()
        self.fleet = self.scratch / ".fleet"
        self.real_before = real_home_state()
        self.make_checkout(self.repo)

    def _cleanup(self) -> None:
        # A junction is unlinked, never walked into, so rmtree cannot reach a real target.
        for folder, dirs, _ in os.walk(self.base, topdown=True, followlinks=False):
            for name in list(dirs):
                path = Path(folder) / name
                if sd.is_link(path):
                    sd._unlink(path)
                    dirs.remove(name)
        self._td.cleanup()

    def make_checkout(self, repo: Path) -> None:
        """A checkout with no `.git`, so the script runs the machine-wide path, and no symlink sources."""
        (repo / "scripts/shell").mkdir(parents=True)
        (repo / "scripts/tray").mkdir()
        (repo / "hooks/agents/agy").mkdir(parents=True)
        (repo / "hooks/projects.toml").write_text("", encoding="utf-8")
        for name in ("install.ps1", "uninstall.ps1", "agy_statusline.py", "config_edit.py"):
            shutil.copy2(REPO / name, repo / name)
        shutil.copy2(REPO / "scripts/shell/fleet_home.ps1", repo / "scripts/shell/fleet_home.ps1")
        # The real discovery step reconciles every registered fleet repo's own links, which a scratch
        # home does not contain; a stub that succeeds keeps the run inside the throwaway tree.
        (repo / "skills/_lib").mkdir(parents=True)
        (repo / "skills/_lib/scoped_discovery.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
        venv = repo / ".venv"
        venv.mkdir()
        cfg = Path(sys.prefix) / "pyvenv.cfg"
        if cfg.is_file():
            shutil.copy2(cfg, venv / "pyvenv.cfg")
        junction(venv / "Scripts", Path(sys.executable).parent)

    def run_script(self, script: str, *args: str, repo: Path | None = None, home_root: bool = True,
                   fleet_home: Path | None = None) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != "FLEET_HOME"}
        env["PATH"] = BARE_PATH
        env["PYTHONUTF8"] = "1"
        if fleet_home is not None:
            env["FLEET_HOME"] = str(fleet_home)
        argv = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str((repo or self.repo) / script)]
        if home_root:
            argv += ["-HomeRoot", str(self.scratch)]
        return subprocess.run(argv + list(args), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=240, env=env, creationflags=NO_WINDOW, check=False)

    def install(self, *args: str, **kw) -> subprocess.CompletedProcess:
        return self.run_script("install.ps1", *args, **kw)

    def uninstall(self, *args: str, **kw) -> subprocess.CompletedProcess:
        return self.run_script("uninstall.ps1", *args, **kw)

    def ok_install(self, *args: str, **kw) -> subprocess.CompletedProcess:
        proc = self.install(*args, **kw)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def read_toml(self, fleet: Path | None = None) -> dict:
        return tomllib.loads(((fleet or self.fleet) / "fleet.toml").read_text(encoding="utf-8"))

    def write_toml(self, kind: str, config_home: Path) -> bytes:
        """Another tree's answer, in the shape the installers write it."""
        self.fleet.mkdir(parents=True, exist_ok=True)

        def esc(path: Path) -> str:
            return str(path).replace("\\", "\\\\")

        (self.fleet / "fleet.toml").write_text(
            f'version = 1\nconfig_kind = "{kind}"\nconfig_home = "{esc(config_home)}"\nfleet_root = "{esc(self.root)}"\n',
            encoding="utf-8")
        return (self.fleet / "fleet.toml").read_bytes()

    def assertLinked(self, name: str, target: Path, fleet: Path | None = None) -> None:
        link = (fleet or self.fleet) / name
        self.assertTrue(link.is_junction(), f"{name} is not a junction")
        self.assertEqual(link.resolve(), target.resolve())

    def assertRealHomeUntouched(self) -> None:
        self.assertEqual(real_home_state(), self.real_before)

    def test_install_writes_the_answer_and_three_junctions_inside_the_scratch_home(self) -> None:
        proc = self.ok_install()
        data = self.read_toml()
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["config_kind"], "fleet-config")
        self.assertEqual(Path(data["config_home"]), self.repo)
        self.assertEqual(Path(data["fleet_root"]), self.root)
        self.assertEqual(data["written_by"], "fleet-config install.ps1")
        self.assertRegex(data["written_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertLinked("config", self.repo)
        self.assertLinked("venv", self.repo / ".venv")
        self.assertLinked("root", self.root)
        self.assertIn("WROTE", proc.stdout)
        self.assertTrue((self.scratch / ".claude/.fleet-config-installed.json").is_file())
        self.assertRealHomeUntouched()

    def test_a_rerun_keeps_the_bytes_and_says_so(self) -> None:
        self.ok_install()
        before = (self.fleet / "fleet.toml").read_bytes()
        proc = self.ok_install()
        self.assertEqual((self.fleet / "fleet.toml").read_bytes(), before)
        self.assertIn("already current", proc.stdout)
        for name in ("config", "venv", "root"):
            self.assertIn("already points at", proc.stdout)
            self.assertLinked(name, {"config": self.repo, "venv": self.repo / ".venv", "root": self.root}[name])

    def test_fleet_root_names_the_folder_holding_the_repos(self) -> None:
        repos = self.base / "elsewhere"
        repos.mkdir()
        self.ok_install("-FleetRoot", str(repos))
        self.assertEqual(Path(self.read_toml()["fleet_root"]), repos)
        self.assertLinked("root", repos)
        self.assertRealHomeUntouched()

    def test_a_fleet_root_that_does_not_exist_stops_before_anything_is_written(self) -> None:
        proc = self.install("-FleetRoot", str(self.base / "nowhere"))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("-FleetRoot is not an existing folder", proc.stdout + proc.stderr)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_a_home_root_that_does_not_exist_stops_before_anything_is_written(self) -> None:
        shutil.rmtree(self.scratch)
        proc = self.install()
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("-HomeRoot is not an existing folder", proc.stdout + proc.stderr)
        self.assertRealHomeUntouched()

    def test_fleet_home_inside_the_scratch_home_redirects_the_whole_answer(self) -> None:
        elsewhere = self.scratch / "chosen-fleet"
        self.ok_install(fleet_home=elsewhere)
        self.assertEqual(self.read_toml(elsewhere)["config_kind"], "fleet-config")
        self.assertLinked("config", self.repo, elsewhere)
        self.assertFalse(self.fleet.exists())
        self.assertRealHomeUntouched()

    def test_fleet_home_outside_the_scratch_home_is_refused(self) -> None:
        outside = self.base / "outside-fleet"
        proc = self.install(fleet_home=outside)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("refuses a FLEET_HOME outside it", proc.stdout + proc.stderr)
        self.assertFalse(outside.exists())
        self.assertRealHomeUntouched()

    @unittest.skipIf(WINDOWS and is_elevated(), "an elevated run never needs the relaunch")
    def test_home_root_refuses_to_elevate_and_writes_nothing(self) -> None:
        (self.repo / "global-CLAUDE.md").write_text("instructions", encoding="utf-8")
        proc = self.install()
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("-HomeRoot refuses to elevate", proc.stdout + proc.stderr)
        # The empty agent folders come first; no link, manifest or fleet home is written.
        written = [p for p in self.scratch.rglob("*") if not p.is_dir() or p.is_junction()]
        self.assertEqual(written, [])
        self.assertFalse(self.fleet.exists())
        self.assertRealHomeUntouched()

    def test_a_home_owned_by_another_config_is_left_untouched_and_reported(self) -> None:
        other = self.base / "other-config"
        other.mkdir()
        before = self.write_toml("fleet-config", other)
        proc = self.install()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual((self.fleet / "fleet.toml").read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.fleet.iterdir()), ["fleet.toml"])
        self.assertIn("owned by another config tree (fleet-config ->", proc.stdout)

    def test_a_home_whose_owner_moved_away_is_taken_over(self) -> None:
        self.write_toml("fleet-config", self.base / "old-place-that-is-gone")
        proc = self.ok_install()
        self.assertEqual(Path(self.read_toml()["config_home"]), self.repo)
        self.assertIn("taking over from a moved checkout", proc.stdout)

    def test_a_vanished_lite_owner_is_not_taken_over(self) -> None:
        before = self.write_toml("fleet-config-lite", self.base / "lite-that-is-gone")
        proc = self.install()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual((self.fleet / "fleet.toml").read_bytes(), before)

    def test_a_folder_with_files_and_no_answer_is_left_untouched(self) -> None:
        self.fleet.mkdir()
        (self.fleet / "notes.txt").write_text("not ours", encoding="utf-8")
        proc = self.install()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertFalse((self.fleet / "fleet.toml").exists())
        self.assertIn("holds files but no fleet.toml", proc.stdout)

    def test_an_empty_folder_is_filled(self) -> None:
        self.fleet.mkdir()
        self.ok_install()
        self.assertEqual(self.read_toml()["config_kind"], "fleet-config")

    def test_a_home_that_is_a_link_into_another_tree_is_never_written_through(self) -> None:
        other = self.base / "other-fleet-home"
        other.mkdir()
        junction(self.fleet, other)
        proc = self.install()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(list(other.iterdir()), [])
        self.assertIn("is a link into another tree", proc.stdout)

    def test_a_missing_venv_is_blocked_and_the_other_links_are_still_made(self) -> None:
        sd._unlink(self.repo / ".venv/Scripts")
        shutil.rmtree(self.repo / ".venv")
        proc = self.install()
        # The venv is also what runs the discovery step, so the exit is non-zero either way.
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("its target does not exist", proc.stdout)
        self.assertFalse((self.fleet / "venv").exists())

    def test_a_real_folder_under_a_link_name_is_never_replaced(self) -> None:
        self.write_toml("fleet-config", self.repo)
        (self.fleet / "root").mkdir()
        (self.fleet / "root/keep.txt").write_text("keep", encoding="utf-8")
        proc = self.install()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("exists and is not a junction", proc.stdout)
        self.assertEqual((self.fleet / "root/keep.txt").read_text(encoding="utf-8"), "keep")

    def test_a_link_pointing_elsewhere_is_repointed_when_this_tree_owns_the_home(self) -> None:
        self.write_toml("fleet-config", self.repo)
        stale = self.base / "stale-root"
        stale.mkdir()
        junction(self.fleet / "root", stale)
        self.ok_install()
        self.assertLinked("root", self.root)
        self.assertTrue(stale.is_dir())

    def test_a_checkout_path_with_a_quote_and_a_space_round_trips(self) -> None:
        odd = self.root / "o'brien clone"
        self.make_checkout(odd)
        self.ok_install(repo=odd)
        self.assertEqual(Path(self.read_toml()["config_home"]), odd)
        self.assertLinked("config", odd)

    def test_uninstall_removes_only_what_the_installer_wrote(self) -> None:
        self.ok_install()
        (self.fleet / "keep.txt").write_text("someone else's", encoding="utf-8")
        proc = self.uninstall()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(sorted(p.name for p in self.fleet.iterdir()), ["keep.txt"])
        self.assertTrue((self.repo / ".venv").is_dir())
        self.assertTrue(self.root.is_dir())
        self.assertRealHomeUntouched()

    def test_uninstall_removes_the_empty_folder_too(self) -> None:
        self.ok_install()
        self.uninstall()
        self.assertFalse(self.fleet.exists())
        self.assertTrue(self.repo.is_dir())

    def test_uninstall_leaves_a_home_another_tree_owns(self) -> None:
        other = self.base / "other-config"
        other.mkdir()
        before = self.write_toml("fleet-config", other)
        proc = self.uninstall()
        self.assertEqual((self.fleet / "fleet.toml").read_bytes(), before)
        self.assertIn("not written by this checkout", proc.stdout)

    def test_uninstall_leaves_a_junction_that_was_pointed_elsewhere(self) -> None:
        self.ok_install()
        sd._unlink(self.fleet / "root")
        moved = self.base / "moved-root"
        moved.mkdir()
        junction(self.fleet / "root", moved)
        proc = self.uninstall()
        self.assertIn("not the junction install.ps1 made", proc.stdout)
        self.assertLinked("root", moved)
        self.assertFalse((self.fleet / "config").exists())
        self.assertTrue(moved.is_dir())

    def test_uninstall_with_no_answer_is_a_report_not_an_error(self) -> None:
        proc = self.uninstall()
        self.assertIn("no fleet paths", proc.stdout)
        self.assertEqual(self.fleet.exists(), False)


if __name__ == "__main__":
    unittest.main()
