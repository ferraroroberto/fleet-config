"""The units that sweep sibling checkouts cost the same however many repos the fleet has.

The spawn budget holds each unit to the count it had on the day it was recorded,
so a unit that started git work once per repo would fail the gate the moment the
fleet grew, with nothing wrong in the new repo. The four sweeping units run here
against a fixture fleet of two repos and again with six, and their process counts
must match. The sweeps' answers over the same fixtures are pinned too, so a
cheaper read can never become a different one.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Dict, List, Tuple
from unittest import mock

from acceptance import architecture_guards as guards
from acceptance.shared import REPO, _Checker, make_checkout, spawns_during

sys.path.insert(0, str(REPO / "skills" / "_lib"))

import git_run  # noqa: E402
from fleet_core import committed_tree, fleet_gate, fleet_repo_scan  # noqa: E402

UNITS = ("_fleet_membership_drift_check", "_fleet_toml_check", "_fleet_gate_check", "_config_map_check")
FEW, MANY = 2, 6
DECLARATION = (
    'layer = "working-pipe"\nicon = "x"\ndescription = "{name}"\n'
    'interfaces = [{{name = "a", kind = "file", doc = "CLAUDE.md"}}]\n'
)
# One gate form per repo, so the survey has to look past the first form to judge them all.
GATE_FILES: Tuple[Dict[str, str], ...] = (
    {"scripts/verify.js": "x\n"},
    {"tests/nested/deep/test_gate.py": "import static_ratchet\n"},
    {"package.json": '{"scripts": {"verify": "node x.js"}}\n'},
    {"tests/test_plain.py": "pass\n"},
)


def _fleet_checkout(root: Path, index: int) -> None:
    name = f"app{index}"
    make_checkout(root, name, {
        ".fleet.toml": DECLARATION.format(name=name),
        "CLAUDE.md": "x\n",
        ".claude/skills/beta/SKILL.md": "x\n",
        ".claude/skills/alpha/SKILL.md": "x\n",
        **GATE_FILES[index % len(GATE_FILES)],
    }, origin=f"https://github.com/ferraroroberto/{name}.git")


def _registry(root: Path, size: int) -> Path:
    path = root.parent / f"projects-{size}.toml"
    path.write_text(
        "".join(f'[app{i}]\ncwd_prefix = "{(root / f"app{i}").as_posix()}"\n\n' for i in range(size))
        + "[global]\narchitecture_ignore = []\n",
        encoding="utf-8",
    )
    return path


def _unit_spawns(root: Path, registry: Path) -> Dict[str, int]:
    """Each sweeping unit's process count against the fixture fleet."""
    counts: Dict[str, int] = {}
    with mock.patch.object(guards, "gate_projects_toml", lambda: registry), \
            mock.patch.object(guards, "_fleet_root", lambda: root), \
            contextlib.redirect_stdout(io.StringIO()):
        for unit in UNITS:
            counts[unit] = spawns_during(getattr(guards, unit))
    return counts


def _builder(skill: str, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO / ".claude" / "skills" / skill / "build_data.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _answer_cases(check: _Checker, root: Path, registry: Path) -> None:
    """What each sweep reads from the fixtures, whatever it costs."""
    names: List[str] = [f"app{i}" for i in range(MANY)]
    found = [d.name for d in fleet_repo_scan.iter_fleet_repos(root, include_ignored=True)]
    check("sweep_spawn: the membership crawl keeps our origins and drops another owner's", found == names,
          f"found {found}")

    survey = fleet_gate.survey(root, registry)
    check("sweep_spawn: the gate survey reads every form from the committed tree",
          survey.gated == {
              "app0": "scripts/verify.js", "app1": "ratchet called from tests/nested/deep/test_gate.py",
              "app2": "package.json scripts.verify", "app4": "scripts/verify.js",
              "app5": "ratchet called from tests/nested/deep/test_gate.py",
          } and survey.ungated == ["app3"] and not survey.unknown,
          fleet_gate.format_report(survey))

    system_map = _builder("system-map", "system_map_build_data_sweep")
    repos = system_map.fleet_repos(registry)
    built = system_map.build({"pipe": []}, repos, [])
    check("sweep_spawn: the system map takes every card from its repo's committed declaration",
          [(card["nm"], card["ds"]) for card in built["pipe"]] == [(n, n) for n in names], f"built {built}")

    config_map = _builder("config-map", "config_map_build_data_sweep")
    skills = config_map.repo_skills(repos)
    check("sweep_spawn: the config map lists every repo's committed skills, sorted",
          skills == [{"repo": n, "items": ["alpha", "beta"]} for n in names], f"listed {skills}")
    coverage = config_map.coverage(repos)
    check("sweep_spawn: the config map counts every repo's CLAUDE.md and .fleet.toml",
          coverage == {"total": MANY, "claude_md": f"{MANY}/{MANY}", "fleet_toml": f"{MANY}/{MANY}"},
          f"counted {coverage}")


def _reader_cases(check: _Checker, root: Path) -> None:
    """The reads no sweep fixture reaches: a linked worktree, and a reader after a failed read."""
    primary, linked = root / "app0", root.parent / "app0-linked"
    git_run.run_git(["-C", str(primary), "worktree", "add", "-q", str(linked)])
    tip = committed_tree.default_commit(primary)
    check("sweep_spawn: a linked worktree reads its primary's default branch",
          tip is not None and committed_tree.default_commit(linked) == tip)

    # A PATH holding only the launcher, laid out as Git for Windows ships it.
    install = root.parent / "git-install"
    launcher, real = install / "cmd" / "git.exe", install / "mingw64" / "bin" / "git.exe"
    for stub in (launcher, real):
        stub.parent.mkdir(parents=True)
        stub.write_bytes(b"")
    check("sweep_spawn: the reader starts the real git behind a launcher, so killing it stops it",
          git_run.killable_git(str(launcher)) == str(real) and git_run.killable_git(str(real)) == "git")

    with committed_tree.CommittedReader([primary]) as reader:
        reader.has_commit(tip)
        reader._process.kill()
        reader._process.wait()
        try:
            reader.has_commit(tip)
            failed = False
        except committed_tree.ReadError:
            failed = True
        check("sweep_spawn: a dead reader raises, never answering 'absent'", failed)
        check("sweep_spawn: the next question after a failed read is answered", reader.has_commit(tip))


def _sweep_spawn_check() -> Tuple[int, int]:
    check = _Checker()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "fleet"
        root.mkdir()
        make_checkout(root, "vendored", {"README.md": "x\n"}, origin="https://github.com/someone-else/vendored.git")
        for index in range(FEW):
            _fleet_checkout(root, index)
        few = _unit_spawns(root, _registry(root, FEW))
        for index in range(FEW, MANY):
            _fleet_checkout(root, index)
        many_registry = _registry(root, MANY)
        many = _unit_spawns(root, many_registry)
        for unit in UNITS:
            check(f"sweep_spawn: {unit} starts no more processes for {MANY} repos than for {FEW} "
                  f"({FEW}: {few[unit]}, {MANY}: {many[unit]})", many[unit] == few[unit])
        _answer_cases(check, root, many_registry)
        _reader_cases(check, root)
    return check.failures, check.total
