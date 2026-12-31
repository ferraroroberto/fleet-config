"""Refuse a write into a fleet package installed in an app's `.venv`.

`.venv/**/site-packages/<package>/` is not in the app's repo, so an edit there
never reaches another computer and the next install of the pin overwrites it.
The fix belongs in project-scaffolding, followed by a release.

Not a hook of its own: `branch_before_edit_guard` asks it about file edits and
`venv_discipline` about shell commands, because both are already wired in every
harness. Only write targets are judged, so reading, copying out of the package
and `pip install` stay allowed. A write made by a script (`python -c`, a
`.py` file) shows the hook no target and is not covered.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import _lib

# Every package project-scaffolding publishes. A new one is added here only.
FLEET_PACKAGES = ("fleet_helpers", "fleet_ratchets")

_PROTECTED_RE = re.compile(
    r"/\.venv/(?:[^/]+/)*?site-packages/(" + "|".join(FLEET_PACKAGES) + r")"
    r"(?:-[^/]*\.dist-info)?(?:/|$)",
    re.IGNORECASE,
)

_QUOTED_RE = re.compile(r"\"[^\"]*\"|'[^']*'")
_REDIRECT_TARGET_RE = re.compile(r">{1,2}\|?\s*(\"[^\"]*\"|'[^']*'|[^\s;|&<>()]+)")
# A cmd.exe switch (`/s`, `/q`) vs. a Git Bash absolute path (`/e/automation/…`)
# — both start with `/`, and treating the second as a flag would drop the
# operand from the very command a guard exists to catch.
_CMD_SWITCH_RE = re.compile(r"^/[A-Za-z]{1,3}$")

# Verbs whose every operand is written, moved away or removed.
_ALL_OPERANDS = frozenset({
    "rm", "del", "erase", "rmdir", "rd", "unlink", "remove-item", "ri",
    "mv", "move", "move-item", "mi", "ren", "rename", "rename-item", "rni",
    "touch", "truncate", "tee", "mkdir", "md", "patch",
})
# PowerShell writers: the path is named or first; the rest is content.
_PATH_THEN_VALUE = frozenset({
    "set-content", "add-content", "ac", "clear-content", "out-file", "tee-object", "new-item", "ni",
})
# Copiers: only the destination is written.
_COPY_VERBS = frozenset({"cp", "copy", "copy-item", "cpi", "install", "ln", "xcopy", "robocopy"})
# Discard sinks, which a relative join would place inside the clause's directory.
_SINKS = frozenset({"$null", "nul", "/dev/null"})
_PATH_PARAMS = ("-path", "-literalpath", "-filepath")
_VALUE_PARAMS = ("-value", "-encoding", "-itemtype", "-inputobject", "-width")
# A flag that names the written file, on any command (`curl -o`, `-OutFile`).
_OUTPUT_PARAMS = {
    "curl": ("-o", "--output"),
    "wget": ("-o",),
    "invoke-webrequest": ("-outfile",),
    "iwr": ("-outfile",),
    "expand-archive": ("-destinationpath",),
    "unzip": ("-d",),
}


def package_of(path: str) -> Optional[str]:
    """The protected package `path` lies in, else None. Lexical: no disk read."""
    text = os.path.normpath(path).replace("\\", "/")
    match = _PROTECTED_RE.search("/" + text)
    return match.group(1).lower() if match else None


def _refuse(path: str, package: str) -> None:
    _lib.block(
        f"Blocked: '{path}' is inside the installed `{package}` package. That copy is not in "
        "this repo: the edit never reaches another computer and the next install of the pin "
        "overwrites it. Fix it in project-scaffolding, release a new version of the package, "
        "then move the app's pin (the Packages sync, then the app's Update)."
    )


def refuse_paths(paths: List[str]) -> None:
    for path in paths:
        package = package_of(path)
        if package:
            _refuse(path, package)


def refuse_edit(payload: Dict[str, Any]) -> None:
    """Refuse an Edit/Write/MultiEdit/NotebookEdit/apply_patch aimed at a package."""
    if _lib.tool_name(payload) == "NotebookEdit":
        raw = _lib.tool_input(payload).get("notebook_path")
        if isinstance(raw, str) and raw:
            refuse_paths([str(_lib.cwd(payload) / raw)])
        return
    edit = _lib.edit_event(payload)
    for change in edit.targets:
        refuse_paths([str(p) for p in (change.source_path, change.path) if p is not None])


def _unquote(token: str) -> str:
    return token.strip("\"'")


def is_flag(token: str) -> bool:
    """True for a `-x` option or a cmd.exe switch; `venv_discipline` reads it too."""
    return token.startswith("-") or bool(_CMD_SWITCH_RE.match(token))


def _redirect_targets(segment: str) -> List[str]:
    # A `>` inside quotes is text, so redirects are located on a masked copy.
    masked = _QUOTED_RE.sub(lambda m: "q" * len(m.group(0)), segment)
    targets = []
    for found in re.finditer(">+", masked):
        match = _REDIRECT_TARGET_RE.match(segment, found.start())
        if match:
            targets.append(_unquote(match.group(1)))
    return targets


def _named(tokens: List[str], names: tuple) -> List[str]:
    """Values of the named parameters in `tokens`, space or `=` form."""
    values = []
    for i, token in enumerate(tokens):
        name, sep, value = token.partition("=")
        if name.lower() in names:
            if sep:
                values.append(value)
            elif i + 1 < len(tokens):
                values.append(tokens[i + 1])
    return values


def _positionals(tokens: List[str], value_params: tuple) -> List[str]:
    out, skip = [], False
    for token in tokens:
        if skip:
            skip = False
        elif is_flag(token):
            skip = token.lower() in value_params
        elif ">" not in token and "<" not in token:
            out.append(token)
    return out


def _command_operands(verb: str, args: List[str]) -> List[str]:
    if verb in _ALL_OPERANDS:
        return _positionals(args, ()) + _named(args, _PATH_PARAMS + ("-destination",))
    if verb in _PATH_THEN_VALUE:
        return _named(args, _PATH_PARAMS) or _positionals(args, _VALUE_PARAMS)[:1]
    if verb in _COPY_VERBS:
        named = _named(args, ("-destination", "-t", "--target-directory"))
        if named:
            return named
        positionals = _positionals(args, _PATH_PARAMS)
        if verb == "robocopy":
            return positionals[1:2]
        # `Copy-Item -Path src dst` leaves one positional, and it is the destination.
        enough = len(positionals) >= (1 if _named(args, _PATH_PARAMS) else 2)
        return positionals[-1:] if enough else []
    if verb in {"sed", "perl"}:
        in_place = any(a.startswith("--in-place") or re.match(r"^-[a-z]*i", a) for a in args)
        return _positionals(args, ()) if in_place else []
    if verb == "dd":
        return [a[3:] for a in args if a.startswith("of=")]
    return _named(args, _OUTPUT_PARAMS.get(verb, ()))


def written_paths(segment: str, _nested: bool = False) -> List[str]:
    """The literal paths one shell clause writes, moves away or deletes."""
    targets = _redirect_targets(segment)
    tokens = _lib.shell_tokens(segment)
    while tokens and (tokens[0] in _lib.COMMAND_PREFIX_WORDS or re.match(r"[A-Za-z_]\w*=", tokens[0])):
        tokens = tokens[1:]
    if not tokens:
        return targets
    verb = Path(_unquote(tokens[0]).lstrip("(")).stem.lower()
    if verb in _lib.NESTED_SHELLS and not _nested:
        for arg in tokens[1:]:
            if arg[:1] in "\"'":
                targets += written_paths(_unquote(arg), _nested=True)
        return targets
    operands = _command_operands(verb, [_unquote(t) for t in tokens[1:]])
    # PowerShell passes several paths as one comma-separated argument.
    return targets + [part for operand in operands for part in operand.split(",") if part]


def refuse_shell_clause(segment: str, base: Path) -> None:
    """Refuse `segment` when a path it writes, resolved against `base`, is in a package."""
    paths = []
    for raw in written_paths(segment):
        text = _lib.msys_to_drive(raw).replace("\\", "/")
        if text.lower() in _SINKS:
            continue
        paths.append(text if re.match(r"^(?:[A-Za-z]:)?/", text) else f"{base.as_posix()}/{text}")
    refuse_paths(paths)
