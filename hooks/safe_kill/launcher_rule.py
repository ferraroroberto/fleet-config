"""Refuse a kill whose target set holds a live app-launcher or session-host process.

Taking either down ends every agent session on the host or the app that runs them.
The rule reads the kill's targets from the command, expands a tree kill over the
live process table, and names the protected pids it found so the caller can narrow
the set. Two shapes are refused without a table because their targets cannot be
read in advance and their walk may follow a reused parent id: inline Python that
kills psutil's recursive children, and a PowerShell walk over `ParentProcessId`
whose parent is a variable. `taskkill /T` checks each child against its direct
parent, so it is the tree kill to use instead.
"""

from __future__ import annotations

import ast
import os
import re
from typing import Callable, List, NamedTuple, Optional, Sequence, Set

import _lib
from safe_kill import process_table

Commands = List[List[str]]

TREE_KILL_ADVICE = (
    "Stop your own tree with `taskkill /T /F /PID <root pid>` (`//T //F //PID` in Git Bash): it compares every "
    "process with its direct parent, so it cannot adopt a stranger that remembers a reused parent id."
)
_PY_KILL_METHODS = {"kill", "terminate", "send_signal"}
_PY_KILL_PROGRAMS = {"taskkill", "taskkill.exe"}
_PARENT_LITERAL_RE = re.compile(r"\bparentprocessid['\"\s)]*(?:=|-eq)\s*['\"]?(\d+)", re.IGNORECASE)
# A whole number standing alone: not part of a word, address, decimal or `:port`.
_INTEGER_RE = re.compile(r"(?<![\w.:$-])\d{1,10}(?![\w.:])")
_PY_PROGRAM_RE = re.compile(r"(?:python[\d.]*w?|py)")
_HERE_STRING_BODY_RE = re.compile(r"@(['\"])\r?\n(.*?)\r?\n\1@", re.DOTALL)


class Targets(NamedTuple):
    pids: Set[int]      # killed alone
    roots: Set[int]     # killed with everything under them
    parents: Set[int]   # every process naming one of these as its parent is killed


def numbers(commands: Commands) -> Set[int]:
    """Every whole number standing alone in `commands`."""
    return {int(n) for words in commands for word in words for n in _INTEGER_RE.findall(word)}


def parent_literals(text: str) -> Set[int]:
    """The parent pids a `ParentProcessId` filter in `text` names."""
    return {int(n) for n in _PARENT_LITERAL_RE.findall(text)}


def _heredoc_bodies(cmd: str) -> List[str]:
    bodies: List[str] = []
    lines = cmd.split("\n")
    at = 0
    while at < len(lines):
        openers = [m.group("delim") for m in _lib.HEREDOC_RE.finditer(lines[at])]
        at += 1
        for delim in openers:
            start = at
            while at < len(lines) and lines[at].strip() != delim:
                at += 1
            bodies.append("\n".join(lines[start:at]))
            at += 1
    return bodies


def inline_python(cmd: str, commands: Commands, stem: Callable[[str], str]) -> List[str]:
    """The Python source `cmd` hands to an interpreter: a `-c` string, or a heredoc or here-string on stdin."""
    source: List[str] = []
    for words in commands:
        if not _PY_PROGRAM_RE.fullmatch(stem(words[0])):
            continue
        args = words[1:]
        if "-c" in args:
            source.extend(args[args.index("-c") + 1:][:1])
        elif "-" in args or all(arg.startswith("-") for arg in args):
            source.extend(_heredoc_bodies(cmd))
            source.extend(match.group(2) for match in _HERE_STRING_BODY_RE.finditer(cmd))
    return source


class PythonKill(NamedTuple):
    pids: Set[int]          # whole numbers the source holds, any of which may be a target
    recursive_walk: bool    # it also calls `children(recursive=True)`


def python_kill(code: str) -> Optional[PythonKill]:
    """What `code` may kill, or None when it calls no kill.

    Read from the parsed calls, so source that only writes or prints such text
    is not a kill. Source that does not parse cannot run either.
    """
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError):
        return None
    calls = [n for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    constants = [n.value for n in nodes if isinstance(n, ast.Constant)]
    if not (any(c.func.attr in _PY_KILL_METHODS for c in calls)
            or any(isinstance(v, str) and v.lower() in _PY_KILL_PROGRAMS for v in constants)):
        return None
    recursive = any(
        c.func.attr == "children" and any(isinstance(v, ast.Constant) and v.value is True
                                          for v in [*c.args, *(k.value for k in c.keywords)])
        for c in calls)
    pids = {int(v) for v in constants
            if type(v) is int or (isinstance(v, str) and v.isascii() and v.isdigit() and len(v) <= 10)}
    return PythonKill(pids, recursive)


def _unreadable_walk(kills: Sequence[PythonKill], loose_sink: bool, words: Sequence[str]) -> Optional[str]:
    """The computed tree walk feeding a kill that cannot be checked in advance, or None."""
    if any(kill.recursive_walk for kill in kills):
        return "psutil `children(recursive=True)`"
    flat = " ".join(words)
    if loose_sink and "parentprocessid" in flat.lower() and "win32_process" in flat.lower() \
            and not _PARENT_LITERAL_RE.search(flat):
        return "a walk over `ParentProcessId`"
    return None


def _venv_roots(registry: object) -> List[str]:
    """The protected projects' `.venv` paths, as configured and with the checkout's link resolved
    (the same checkout is reached through two drive letters)."""
    names = set(registry.globals.never_kill_projects)
    prefixes = [str(p.cwd_prefix) for p in registry.projects if p.name in names]
    return sorted({f"{base}/.venv" for prefix in prefixes for base in (prefix, os.path.realpath(prefix))})


def check(cmd: str, commands: Commands, targets: Targets, loose_sink: bool,
          stem: Callable[[str], str], registry_fn: Callable[[], object]) -> "tuple[Optional[str], Optional[str]]":
    """`(refusal, warning)` for the kills in `cmd`; both None when nothing protected is in reach.

    `loose_sink` is True when some kill names no pid itself (`$_`, a variable), so
    every number in the command may be one of its targets.
    """
    words = [word for command in commands for word in command]
    kills = [kill for code in inline_python(cmd, commands, stem) if (kill := python_kill(code))]
    walk = _unreadable_walk(kills, loose_sink, words)
    if walk:
        return (f"Blocked: a kill fed by {walk}. That walk can follow a reused parent id into another tree, "
                f"app-launcher's included, and its targets cannot be checked first. {TREE_KILL_ADVICE}"), None
    pids = targets.pids.union(*(kill.pids for kill in kills)) | (numbers(commands) if loose_sink else set())
    if not (pids or targets.roots or targets.parents):
        return None, None
    try:
        table = process_table.read_table()
    except OSError as exc:
        _lib.logger.warning("⚠️ safe_kill_guard: process table unreadable (%s)", exc)
        return None, (f"⚠️ NOT CONFIRMED: the process table could not be read ({exc}), so this kill was not checked "
                      "for app-launcher or session-host processes. List the target pids before going on.")
    reach = {pid for pid in pids if pid in table}
    for root in targets.roots:
        reach |= process_table.descendants(table, root)
    for parent in targets.parents:
        reach |= process_table.children_by_id(table, parent)
    registry = registry_fn()
    roots, ports = _venv_roots(registry), registry.globals.never_kill_ports
    hits = [table[pid] for pid in sorted(reach) if process_table.is_protected(table[pid], roots, ports)]
    if not hits:
        # Only pids the command names: a stray number (`Start-Sleep 4`) is rarely a target.
        blank = [pid for pid in sorted(reach & (targets.pids | targets.roots)) if not (table[pid].exe or table[pid].cmdline)]
        return None, (f"⚠️ NOT CONFIRMED: Windows would not say what {', '.join(map(str, blank))} runs, so whether this "
                      "kill reaches app-launcher or a session host is unknown.") if blank else None
    _lib.logger.info("safe_kill_guard: refused a kill reaching protected pids %s", [p.pid for p in hits])
    return ("Blocked: this kill would reach live app-launcher or session-host processes: "
            + ", ".join(f"{p.pid} ({p.name})" for p in hits)
            + ". Stopping them takes down the launcher or every agent session. Leave those pids out and stop only "
            f"processes you started. {TREE_KILL_ADVICE} To restart app-launcher itself, use its `tray.bat --restart`."
            ), None
