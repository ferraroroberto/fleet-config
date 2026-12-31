"""Static AST spawn-flag scanner (fleet-config#502).

Split out of the former tests/run_acceptance.py god-module: concern (c) --
`_missing_creationflags_in_tree` / `_spawn_imports_in_tree` check every
`subprocess.*`/`.Popen(...)` call site under hooks/, skills/_lib/, and
.claude/skills/*/ and flag any missing `creationflags=...NO_WINDOW` (a
console-flash on a headless spawn, fleet-config#412), plus
`_no_window_unit_check`, the `_x_unit_check`-shaped wrapper the acceptance
matrix actually calls.

Also home to the sibling call-site gate `_git_wrapper_unit_check`
(fleet-config#677, fleet-config#728): the same trees, scanned for a
hand-rolled `subprocess.<spawn>(["git"/"gh", ...])` that bypasses the tier's
`run_git`/`run_gh` wrapper and so silently opts out of `GIT_OPTIONAL_LOCKS=0`
(fleet-config#667) or the `gh` UTF-8-decoding/NO_WINDOW combo (fleet-config#679).
Same shape of defect, same static-AST answer, hence the same module.

And `_origin_slug_wrapper_unit_check`: the same trees,
scanned for a hand-rolled `re.compile`/`re.search`/`re.match`/`re.fullmatch`
whose pattern string parses a GitHub remote URL, bypassing the shared
`git_run.slug_from_url`/`origin_slug` parser -- four near-identical copies of
that one regex existed before this check, caught by `/codebase-audit`'s
duplication bucket two runs running.
"""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Iterator, Tuple

from acceptance.shared import HOOKS, REPO, _Checker

# Directories whose Python is *runtime* code — it spawns executables under a
# console-less parent (a scheduled `claude -p` job, a tray, a hook). `tests/` is
# excluded on purpose: the acceptance suite runs from a real console, and several
# cases assert on spawn kwargs, so forcing the flag there would be noise.
_SPAWN_SCAN_DIRS = ("hooks", "skills", ".claude/skills")
# Not ours: Claude Code's account skill sync writes Anthropic's skills into
# ~/.claude/skills/synced/, which the install junction maps onto skills/ here
# (gitignored, but this scan walks the disk, not the index).
_SPAWN_SCAN_EXCLUDE = ("skills/synced",)
_SPAWN_ATTRS = {"run", "Popen", "call", "check_output", "check_call"}


def _vendored_dests() -> "tuple[str, ...]":
    """`[vendored]` destinations as repo-relative posix paths: byte copies from project-scaffolding that
    this repo never edits, so its own spawn, git and single-home conventions cannot be applied to them
    (the scaffold's gate covers them at the source)."""
    sys.path.insert(0, str(REPO / "skills" / "_lib"))
    from fleet_core import fleet_toml  # noqa: E402

    data, _ = fleet_toml.load_checked(REPO)
    entries = (data or {}).get("vendored", {})
    return tuple(str(e["dest"]).strip("/") for e in entries.values() if isinstance(e, dict) and e.get("dest"))


def _runtime_py_files() -> "list[Path]":
    """Every `.py` under `_SPAWN_SCAN_DIRS`, minus `__pycache__`, `_SPAWN_SCAN_EXCLUDE` and the
    `[vendored]` copies, plus the repo-root modules (`codex_model_policy.py`
    and its siblings run from `install.ps1` — runtime code outside the three
    trees, which is how an inline `NO_WINDOW` ternary sat there unseen,
    fleet-config#930)."""
    files: list[Path] = sorted(REPO.glob("*.py"))
    vendored = _vendored_dests()
    for rel in _SPAWN_SCAN_DIRS:
        for py in sorted((REPO / rel).rglob("*.py")):
            label = py.relative_to(REPO).as_posix()
            if "__pycache__" in py.parts or label.startswith(tuple(f"{d}/" for d in _SPAWN_SCAN_EXCLUDE)):
                continue
            if label in vendored or label.startswith(tuple(f"{d}/" for d in vendored)):
                continue
            files.append(py)
    return files


def _scan(matcher: "Callable[[ast.Module, str], list[str]]",
          wanted: "Callable[[str], bool]" = lambda _label: True) -> "list[str]":
    """`matcher(tree, label)`'s offenders over every runtime file whose label is `wanted`, parsed
    with `ast` so a commented-out or string-literal example can't produce a false positive. A file
    that does not parse is an offender too, never a clean one."""
    offenders: list[str] = []
    for py in _runtime_py_files():
        label = py.relative_to(REPO).as_posix()
        if not wanted(label):
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        except (OSError, SyntaxError) as exc:  # pragma: no cover - byte-compile catches these first
            offenders.append(f"{label}: unparseable ({exc})")
            continue
        offenders.extend(matcher(tree, label))
    return offenders


def _flagged_lines(matcher: "Callable[[ast.Module, str], list[str]]", source: str) -> "set[int]":
    """The line numbers `matcher` reports in `source`, for the synthetic cases."""
    return {int(o.rsplit(":", 1)[1]) for o in matcher(ast.parse(source), "synthetic")}


def _check_lines(check: _Checker, lines: "set[int]", cases: "tuple[tuple[int, bool, str], ...]") -> None:
    """One check per `(line, reported, label)` case of a synthetic source."""
    for line, reported, label in cases:
        check(label, (line in lines) is reported, f"offending lines seen: {sorted(lines)}")


def _spawn_calls(tree: ast.Module) -> "Iterator[ast.Call]":
    """Every `subprocess.<spawn>(...)` call. `from subprocess import Popen` would evade this
    Attribute match; `_spawn_imports_in_tree` asserts nobody uses it."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if (isinstance(fn, ast.Attribute) and fn.attr in _SPAWN_ATTRS
                and isinstance(fn.value, ast.Name) and fn.value.id == "subprocess"):
            yield node


def _resolves_to_no_window(node) -> bool:
    """True if a `creationflags=` value provably resolves to the shared
    `NO_WINDOW` constant (directly, via attribute access, or OR'd into a
    combined-flags expression like `CREATE_NEW_PROCESS_GROUP | _lib.NO_WINDOW`
    for a long-lived child, cf. CLAUDE.md's `_no_window_flags()` pattern).

    Deliberately conservative: a bare `0`, a re-inlined
    `subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0` ternary (the
    exact drift CLAUDE.md forbids), or any other expression that isn't provably
    `NO_WINDOW` does NOT resolve, so it's reported as an offender rather than
    silently trusted (fleet-config#503)."""
    if isinstance(node, ast.Name):
        return node.id == "NO_WINDOW"
    if isinstance(node, ast.Attribute):
        return node.attr == "NO_WINDOW"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _resolves_to_no_window(node.left) or _resolves_to_no_window(node.right)
    return False


def _missing_creationflags_in_tree(tree, label: str) -> "list[str]":
    """Every spawn call in `tree` that either omits `creationflags=` entirely or passes a value
    that doesn't provably resolve to `NO_WINDOW`, as `label:line` strings."""
    offenders: list[str] = []
    for node in _spawn_calls(tree):
        kw = next((kw for kw in node.keywords if kw.arg == "creationflags"), None)
        if kw is None or not _resolves_to_no_window(kw.value):
            offenders.append(f"{label}:{node.lineno}")
    return offenders


# The only two sanctioned definitions of the flag (fleet-config#399, #412). The
# scan above accepts any name spelled `NO_WINDOW`, so a module that re-inlines
# the ternary under that name would pass it; this is what catches that.
_NO_WINDOW_HOMES = {"hooks/_lib.py", "skills/_lib/no_window.py"}


def _no_window_redefinitions_in_tree(tree, label: str) -> "list[str]":
    """Every module-level or nested assignment to `NO_WINDOW` in `tree`."""
    return [
        f"{label}:{node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        and any(isinstance(t, ast.Name) and t.id == "NO_WINDOW"
                for t in (node.targets if isinstance(node, ast.Assign) else [node.target]))
    ]


def _spawn_imports_in_tree(tree, label: str) -> "list[str]":
    """Every `from subprocess import <spawn>` in `tree`. That form is bare-name-called, so the
    spawn scan cannot see it; keeping the count at zero is what makes the scan a sound gate."""
    return [
        f"{label}:{node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "subprocess"
        and any(a.name in _SPAWN_ATTRS for a in node.names)
    ]


# The two files allowed to spawn `git`/`gh` directly: they *are* the wrappers.
# Every other runtime file must route through `_lib.run_git`/`_lib.run_gh`
# (hooks tier) or `git_run.run_git`/`git_run.run_gh` (skills tier) so
# `GIT_OPTIONAL_LOCKS=0`/UTF-8 decoding and `NO_WINDOW` apply everywhere, not
# just wherever someone remembered (fleet-config#677, fleet-config#728).
_GIT_WRAPPER_FILES = {"hooks/_lib.py", "skills/_lib/git_run.py"}
_GH_WRAPPER_FILES = _GIT_WRAPPER_FILES

# The one file allowed to parse a GitHub remote URL with its own regex: it
# *is* the shared `slug_from_url`/`origin_slug` parser every other runtime
# file routes through instead -- four near-identical
# regexes existed before this gate (`design_review/filing.py`'s `_REMOTE_RE`,
# `branch_residue.py`'s `_SLUG_RE`, `chief/chief_sweep.py`'s inline pattern,
# `e2e_value/sources.py`'s), surfaced by `/codebase-audit` two runs in a row.
_ORIGIN_SLUG_OWNER_FILE = "skills/_lib/git_run.py"
_RE_PATTERN_ATTRS = {"compile", "search", "match", "fullmatch"}


def _argv_head_exe(node) -> "str | None":
    """The bare executable name of a spawn call's first positional argument,
    if it's a list literal whose first element is a string constant — else
    `None`.

    Deliberately literal-only: a spawn built from a variable can't be judged
    statically, and guessing would make the gate noisy rather than sound. The
    hand-rolled sites this exists to catch are all written out inline."""
    if not node.args:
        return None
    argv = node.args[0]
    if not (isinstance(argv, ast.List) and argv.elts):
        return None
    head = argv.elts[0]
    if not (isinstance(head, ast.Constant) and isinstance(head.value, str)):
        return None
    return head.value.replace("\\", "/").rsplit("/", 1)[-1]


def _raw_exe_spawns_in_tree(tree, label: str, exe_names: "set[str]") -> "list[str]":
    """Every spawn call in `tree` whose argv head resolves to one of `exe_names`."""
    return [f"{label}:{node.lineno}" for node in _spawn_calls(tree) if _argv_head_exe(node) in exe_names]


def _raw_exe_spawn_sites(exe_names: "set[str]", wrapper_files: "set[str]") -> "list[str]":
    """Every hand-rolled spawn of `exe_names`, outside the files that are supposed to contain one."""
    return _scan(lambda tree, label: _raw_exe_spawns_in_tree(tree, label, exe_names),
                 lambda label: label not in wrapper_files)


def _git_wrapper_unit_check() -> Tuple[int, int]:
    """No runtime file hand-rolls a `git`/`gh` spawn around its tier's
    `run_git`/`run_gh` (#677, #728).

    `run_git` is not a style preference: it is where `GIT_OPTIONAL_LOCKS=0`
    lives, the fix for the stranded 0-byte `index.lock` that left nine repos
    unable to commit for fifteen days (fleet-config#667). `run_gh` is the same
    fix for the `gh` CLI's own drifted UTF-8-decoding/timeout/NO_WINDOW combo
    (fleet-config#728, fleet-config#679). A raw `subprocess.run(["git"/"gh",
    ...])` silently opts back out of either, and — exactly like an
    unsuppressed spawn — nothing at runtime says so: every affected command
    keeps exiting 0 and printing the right answer. So the gate is static, and
    it sits beside the NO_WINDOW scanner it mirrors.
    """
    check = _Checker()

    offenders = _raw_exe_spawn_sites({"git", "git.exe"}, _GIT_WRAPPER_FILES)
    check(f"git_wrapper: no hand-rolled `git` spawn in {', '.join(_SPAWN_SCAN_DIRS)} "
          f"(route through run_git; wrappers exempt: {', '.join(sorted(_GIT_WRAPPER_FILES))})",
          not offenders,
          "hand-rolled git spawns at:\n" + "\n".join(offenders))

    gh_offenders = _raw_exe_spawn_sites({"gh", "gh.exe"}, _GH_WRAPPER_FILES)
    check(f"gh_wrapper: no hand-rolled `gh` spawn in {', '.join(_SPAWN_SCAN_DIRS)} "
          f"(route through run_gh; wrappers exempt: {', '.join(sorted(_GH_WRAPPER_FILES))})",
          not gh_offenders,
          "hand-rolled gh spawns at:\n" + "\n".join(gh_offenders))

    synthetic = (
        "import subprocess\n"
        "subprocess.run(['git', 'diff', '--cached'], creationflags=_lib.NO_WINDOW)\n"
        "subprocess.run([GIT_EXE, 'status'], creationflags=_lib.NO_WINDOW)\n"
        "subprocess.run(['gh', 'issue', 'view'], creationflags=_lib.NO_WINDOW)\n"
        "_lib.run_git(['-C', repo, 'diff', '--cached'])\n"
        "subprocess.Popen(['git', 'fetch'], creationflags=_lib.NO_WINDOW)\n"
        "_lib.run_gh(['issue', 'view'])\n"
        "subprocess.Popen(['gh', 'issue', 'comment'], creationflags=_lib.NO_WINDOW)\n"
    )
    _check_lines(check, _flagged_lines(lambda t, lb: _raw_exe_spawns_in_tree(t, lb, {"git", "git.exe"}), synthetic), (
        (2, True, "git_wrapper: a literal `subprocess.run(['git', ...])` is reported"),
        (3, False, "git_wrapper: a non-literal argv head is NOT reported (unjudgeable statically)"),
        (4, False, "git_wrapper: a non-git spawn (`gh`) is NOT reported"),
        (5, False, "git_wrapper: a `run_git` call is NOT reported"),
        (6, True, "git_wrapper: `subprocess.Popen(['git', ...])` is reported too"),
    ))
    _check_lines(check, _flagged_lines(lambda t, lb: _raw_exe_spawns_in_tree(t, lb, {"gh", "gh.exe"}), synthetic), (
        (4, True, "gh_wrapper: a literal `subprocess.run(['gh', ...])` is reported"),
        (2, False, "gh_wrapper: a non-gh spawn (`git`) is NOT reported"),
        (7, False, "gh_wrapper: a `run_gh` call is NOT reported"),
        (8, True, "gh_wrapper: `subprocess.Popen(['gh', ...])` is reported too"),
    ))

    return check.failures, check.total


_MERGE_WRAPPER_FILE = "skills/_lib/ui_proof/merge.py"
_MERGE_SCAN_PREFIXES = ("skills/", ".claude/skills/")
_MERGE_CMD_RE = re.compile(r"^\s*gh(?:\.exe)?\s+pr\s+merge\b")


def _raw_merge_sites_in_tree(tree, label: str) -> "list[str]":
    """Every literal `gh pr merge` in a parsed `tree`, as `label:line`: a list or
    tuple with adjacent `"pr", "merge"` strings (the argv `run_gh` or a spawn
    takes), or a call whose first argument is a whole `gh pr merge ...` command
    string (a `shell=True` spawn). Prose that merely mentions the command is
    neither shape."""
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.List, ast.Tuple)):
            words = [e.value if isinstance(e, ast.Constant) and isinstance(e.value, str) else None
                     for e in node.elts]
            if any(a == "pr" and b == "merge" for a, b in zip(words, words[1:])):
                offenders.append(f"{label}:{node.lineno}")
        elif isinstance(node, ast.Call) and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str) and _MERGE_CMD_RE.match(first.value):
                offenders.append(f"{label}:{node.lineno}")
    return offenders


_WORKTREE_REMOVE_FILE = "skills/_lib/worktree/gitops.py"
_WORKTREE_NAME_RE = re.compile(r"(?:^|_)(?:wt|worktree)(?:_|$)", re.IGNORECASE)


def _raw_worktree_removals_in_tree(tree, label: str) -> "list[str]":
    """Every scripted worktree removal in a parsed `tree`, as `label:line`: adjacent
    `"worktree", "remove"` strings in an argv literal or a call's arguments, or an
    `rmtree` of something named as a worktree (`wt`, `old_worktree`, `self.wt`)."""
    offenders: list[str] = []
    for node in ast.walk(tree):
        items = node.elts if isinstance(node, (ast.List, ast.Tuple)) else node.args if isinstance(node, ast.Call) else []
        words = [e.value if isinstance(e, ast.Constant) else None for e in items]
        raw = any(a == "worktree" and b == "remove" for a, b in zip(words, words[1:]))
        if isinstance(node, ast.Call) and node.args:
            called = getattr(node.func, "attr", getattr(node.func, "id", ""))
            target = getattr(node.args[0], "attr", getattr(node.args[0], "id", ""))
            raw = raw or (called == "rmtree" and bool(_WORKTREE_NAME_RE.search(target)))
        if raw:
            offenders.append(f"{label}:{node.lineno}")
    return offenders


def _worktree_removal_unit_check() -> Tuple[int, int]:
    """No runtime file removes a worktree except through `worktree/gitops.py`.

    `git worktree remove` deletes through a junction, and every worktree's `.venv`
    is one. The `venv_discipline` hook reads only the commands an agent types, so
    a removal a script spawns is unguarded unless it goes through the one module
    that strips the links first.
    """
    check = _Checker()

    offenders = _scan(_raw_worktree_removals_in_tree, lambda label: label != _WORKTREE_REMOVE_FILE)
    check(f"worktree_removal: no raw worktree removal in {', '.join(_SPAWN_SCAN_DIRS)} (use `remove_worktree` or "
          f"`remove_scratch_worktree`; exempt: {_WORKTREE_REMOVE_FILE})",
          not offenders,
          "raw worktree removals at:\n" + "\n".join(offenders))

    synthetic = (
        "import shutil\n"
        "git_run.run_git(['-C', repo, 'worktree', 'remove', '--force', str(wt)])\n"
        "_git(repo, 'worktree', 'remove', str(tmp))\n"
        "shutil.rmtree(old_worktree, ignore_errors=True)\n"
        "shutil.rmtree(self.wt)\n"
        "git_run.run_git(['worktree', 'list'])\n"
        "shutil.rmtree(scratch)\n"
        "print('never run git worktree remove by hand')\n"
    )
    _check_lines(check, _flagged_lines(_raw_worktree_removals_in_tree, synthetic), (
        (2, True, "worktree_removal: an argv holding 'worktree', 'remove' is reported"),
        (3, True, "worktree_removal: a git wrapper called with 'worktree', 'remove' is reported"),
        (4, True, "worktree_removal: `rmtree` of a worktree-named variable is reported"),
        (5, True, "worktree_removal: `rmtree` of a worktree-named attribute is reported"),
        (6, False, "worktree_removal: another `git worktree` verb is NOT reported"),
        (7, False, "worktree_removal: `rmtree` of another folder is NOT reported"),
        (8, False, "worktree_removal: prose naming the command is NOT reported"),
    ))

    return check.failures, check.total


def _merge_wrapper_unit_check() -> Tuple[int, int]:
    """No skill merges a PR except through `ui_proof merge`.

    The `ui_proof_merge_guard` hook reads only the commands an agent types, so a
    `gh pr merge` that a script spawns skips the visual-proof check without a
    trace: the merge succeeds and nothing says the check never ran. The helper
    carries the same gate, and this static scan keeps every scripted merge on it.
    """
    check = _Checker()

    offenders = _scan(_raw_merge_sites_in_tree,
                      lambda label: label != _MERGE_WRAPPER_FILE and label.startswith(_MERGE_SCAN_PREFIXES))
    check(f"merge_wrapper: no literal `gh pr merge` in {', '.join(_MERGE_SCAN_PREFIXES)} "
          f"(merge through `ui_proof merge`; helper exempt: {_MERGE_WRAPPER_FILE})",
          not offenders,
          "scripted merges outside the helper at:\n" + "\n".join(offenders))

    synthetic = (
        "import subprocess\n"
        "git_run.run_gh(['pr', 'merge', '7', '--squash'])\n"
        "subprocess.run(['gh', 'pr', 'merge', str(n)], creationflags=NO_WINDOW)\n"
        "subprocess.run('gh pr merge 7 --auto', shell=True, creationflags=NO_WINDOW)\n"
        "print('run `gh pr merge` after the gate')\n"
        "git_run.run_gh(['pr', 'view', '7'])\n"
        "ALLOWED = ('pr merge', 'pr create')\n"
    )
    _check_lines(check, _flagged_lines(_raw_merge_sites_in_tree, synthetic), (
        (2, True, "merge_wrapper: `run_gh(['pr', 'merge', ...])` is reported"),
        (3, True, "merge_wrapper: `subprocess.run(['gh', 'pr', 'merge', ...])` is reported"),
        (4, True, "merge_wrapper: a `shell=True` `gh pr merge` string is reported"),
        (5, False, "merge_wrapper: prose naming the command is NOT reported"),
        (6, False, "merge_wrapper: another `gh pr` verb is NOT reported"),
        (7, False, "merge_wrapper: a lone 'pr merge' string is NOT reported"),
    ))

    return check.failures, check.total


def _no_window_unit_check() -> Tuple[int, int]:
    """Windows console suppression on every runtime subprocess spawn (#412).

    The global CLAUDE.md convention ("Subprocess spawns must suppress the console
    window (Windows)", #399) is invisible at runtime on this box — an unsuppressed
    spawn only misbehaves under a *console-less* parent, which is exactly where
    nobody is watching: the scheduled `claude -p` jobs behind every
    `run-weekly.bat`. So the gate is static: parse the runtime trees and assert
    every spawn carries `creationflags`, plus assert the two tiers' `NO_WINDOW`
    definitions agree so the intentional duplication cannot drift.
    """
    sys.path.insert(0, str(HOOKS))
    sys.path.insert(0, str(REPO / "skills" / "_lib"))
    import _lib  # noqa: E402
    import no_window  # noqa: E402

    check = _Checker()

    vendored = _vendored_dests()
    scanned = [p.relative_to(REPO).as_posix() for p in _runtime_py_files()]
    check("no_window: no [vendored] copy is in the runtime scan",
          bool(vendored) and not any(s in vendored or s.startswith(tuple(f"{d}/" for d in vendored)) for s in scanned),
          f"vendored copies scanned: {[s for s in scanned if s in vendored]}")

    expected = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    check("no_window: skills/_lib NO_WINDOW == CREATE_NO_WINDOW on win32, else 0",
          no_window.NO_WINDOW == expected, f"got {no_window.NO_WINDOW!r}, want {expected!r}")
    check("no_window: hooks/_lib NO_WINDOW agrees with the skills-tier copy",
          _lib.NO_WINDOW == no_window.NO_WINDOW,
          f"hooks={_lib.NO_WINDOW!r} skills={no_window.NO_WINDOW!r}")

    redefinitions = _scan(_no_window_redefinitions_in_tree, lambda label: label not in _NO_WINDOW_HOMES)
    check("no_window: NO_WINDOW is defined only in hooks/_lib.py and "
          "skills/_lib/no_window.py; everything else imports it (#930)",
          not redefinitions, "\n".join(redefinitions))
    check("no_window: the redefinition matcher still sees an inline ternary",
          _no_window_redefinitions_in_tree(ast.parse(
              'NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0\n'), "probe")
          == ["probe:1"])

    import_offenders = _scan(_spawn_imports_in_tree)
    check("no_window: no runtime file uses `from subprocess import <spawn>` "
          "(would evade the scan below)",
          not import_offenders, "\n".join(import_offenders))

    offenders = _scan(_missing_creationflags_in_tree)
    check(f"no_window: every subprocess spawn in {', '.join(_SPAWN_SCAN_DIRS)} "
          "passes creationflags resolving to NO_WINDOW",
          not offenders,
          "missing/non-NO_WINDOW creationflags at:\n" + "\n".join(offenders))

    # Negative cases: the matcher must reject a value that merely *has* the `creationflags`
    # keyword but doesn't provably resolve to NO_WINDOW — `creationflags=0` and the exact
    # re-inlined ternary CLAUDE.md forbids — while accepting the two legitimate shapes.
    negative_src = (
        "import subprocess\n"
        "import sys\n"
        "subprocess.run(cmd, creationflags=0)\n"
        "subprocess.run(cmd, creationflags=(subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0))\n"
        "subprocess.run(cmd, creationflags=_lib.NO_WINDOW)\n"
        "subprocess.Popen(cmd, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | _lib.NO_WINDOW)\n"
        "subprocess.run(cmd)\n"
    )
    _check_lines(check, _flagged_lines(_missing_creationflags_in_tree, negative_src), (
        (3, True, "no_window: creationflags=0 is reported as an offender"),
        (4, True, "no_window: re-inlined win32-ternary creationflags is reported as an offender"),
        (5, False, "no_window: creationflags=_lib.NO_WINDOW is NOT reported as an offender"),
        (6, False, "no_window: combined CREATE_NEW_PROCESS_GROUP | _lib.NO_WINDOW is NOT reported as an offender"),
        (7, True, "no_window: a spawn with no creationflags at all is reported as an offender"),
    ))

    return check.failures, check.total


def _github_url_regex_sites_in_tree(tree, label: str) -> "list[str]":
    """Every `re.compile`/`re.search`/`re.match`/`re.fullmatch` call in a
    parsed `tree` whose pattern argument is a string literal containing
    `github.com`, as `label:line` strings -- the shape of a hand-rolled
    GitHub-remote-URL parser. Shared by the real file
    scan below and its synthetic unit cases."""
    offenders: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Attribute) and fn.attr in _RE_PATTERN_ATTRS
                and isinstance(fn.value, ast.Name) and fn.value.id == "re"):
            continue
        if not node.args:
            continue
        pattern = node.args[0]
        # The real patterns all escape the dot (`github\.com`) and strip an
        # optional `.git` suffix, so match on the three substrings rather
        # than a literal `github.com` -- narrow enough that an unrelated
        # regex that merely mentions a github.com *issue/PR* URL (no `.git`
        # clone-URL shape) is not reported.
        if (isinstance(pattern, ast.Constant) and isinstance(pattern.value, str)
                and "github" in pattern.value and ".com" in pattern.value and ".git" in pattern.value):
            offenders.append(f"{label}:{node.lineno}")
    return offenders


def _origin_slug_wrapper_unit_check() -> Tuple[int, int]:
    """No runtime file hand-rolls its own GitHub-remote-URL -> `owner/repo`
    regex around the shared `git_run.slug_from_url`/`origin_slug`
   .

    Four near-identical regexes parsed the same `origin` remote URL their
    own way before this gate existed, surfaced by the same `/codebase-audit`
    duplication bucket two runs in a row -- the defect is silent at runtime,
    exactly like an unsuppressed console spawn: every copy parses correctly
    today, so nothing fails until the next one drifts (a missing `.git`
    strip, a tightened/loosened character class). So the gate is static,
    mirroring `_git_wrapper_unit_check`'s shape.
    """
    check = _Checker()

    offenders = _scan(_github_url_regex_sites_in_tree, lambda label: label != _ORIGIN_SLUG_OWNER_FILE)
    check(f"origin_slug_wrapper: no hand-rolled GitHub-remote-URL regex in "
          f"{', '.join(_SPAWN_SCAN_DIRS)} (route through git_run.slug_from_url / "
          f"origin_slug; owner: {_ORIGIN_SLUG_OWNER_FILE})",
          not offenders,
          "hand-rolled GitHub-URL regex sites at:\n" + "\n".join(offenders))

    synthetic = (
        "import re\n"
        "_SLUG_RE = re.compile(r'github\\.com[:/]([^/]+)/([^/\\s]+?)(?:\\.git)?/?$')\n"
        "m = re.search(r'github\\.com[:/]([\\w.-]+/[\\w.-]+?)(?:\\.git)?/?$', url)\n"
        "other = re.compile(r'^[A-Za-z][\\w-]*/(\\d+)(?:-|$)')\n"
        "slug = git_run.slug_from_url(url)\n"
    )
    _check_lines(check, _flagged_lines(_github_url_regex_sites_in_tree, synthetic), (
        (2, True, "origin_slug_wrapper: a module-level `_SLUG_RE = re.compile(...github.com...)` is reported"),
        (3, True, "origin_slug_wrapper: an inline `re.search(...github.com...)` is reported"),
        (4, False, "origin_slug_wrapper: an unrelated regex (no github.com) is NOT reported"),
        (5, False, "origin_slug_wrapper: a `git_run.slug_from_url` call is NOT reported"),
    ))

    return check.failures, check.total
