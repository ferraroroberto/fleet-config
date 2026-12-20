"""The deterministic parts of the four-question resting-state check, over one `BranchDiff`.

  vendored_edits  question 4: a changed path under a `[vendored]` dest, unless the same diff
                  moves that component's `sha` (a re-vendor). Strict: the answer is a fact.
  mirror_hints    question 2: tracked Markdown the diff left alone that names a changed code
                  file. A hint for the model to read, never a verdict.
  dup_names       question 3: a top-level Python or JavaScript function the diff adds whose name
                  is already defined at top level in another file. A hint, never a verdict.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path, PurePosixPath
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import git_run  # noqa: E402
from vendored_drift import parse_vendored_manifest  # noqa: E402

from resting_check import branch_diff  # noqa: E402
from resting_check.branch_diff import BranchDiff  # noqa: E402

MANIFEST = ".fleet.toml"
CODE_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".ps1", ".bat", ".cmd", ".sh", ".css", ".html"}
PY_SUFFIXES = {".py"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}

# Top level only: a method name (`run`, `render`) recurs across classes by design and would bury the hint.
_PY_DEF = re.compile(r"^(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(")
_JS_DEF = re.compile(
    r"^(?:export\s+(?:default\s+)?)?(?:"
    r"(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\("
    r"|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>))"
)
# Entry points and lifecycle names every module may define; a shared name there is not a copy.
_COMMON_NAMES = {"main", "setup", "teardown", "init", "run", "default", "handler", "report", "parse_args"}
# A git grep over the whole tree for the added names; a slow disk still answers well inside this.
GREP_TIMEOUT_S = 60


class VendoredResult(NamedTuple):
    edits: List[Tuple[str, str]]
    revendored: List[str]


def _under(path: str, dest: str) -> bool:
    dest = dest.strip().strip("/")
    return bool(dest) and (path == dest or path.startswith(dest + "/"))


def vendored_edits(repo: Path, diff: BranchDiff) -> "VendoredResult | str":
    """Changed paths under a vendored dest with their component, or a reason the manifest is unreadable."""
    manifest = repo / MANIFEST
    try:
        head = parse_vendored_manifest(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return f"{MANIFEST} unreadable: {exc}"
    try:
        base = parse_vendored_manifest(branch_diff.show(repo, diff.base, MANIFEST) or "")
    except tomllib.TOMLDecodeError:
        base = {}
    revendored = {k for k, e in head.items() if str(base.get(k, {}).get("sha", "")) != str(e.get("sha", ""))}
    edits: List[Tuple[str, str]] = []
    touched: Set[str] = set()
    for path in diff.paths:
        for key, entry in head.items():
            if not _under(path, str(entry.get("dest", ""))):
                continue
            if key in revendored:
                touched.add(key)
            else:
                edits.append((path, key))
    return VendoredResult(edits, sorted(touched))


def _is_test(path: str) -> bool:
    parts = PurePosixPath(path).parts
    name = parts[-1] if parts else ""
    return "tests" in parts or name.startswith("test_") or ".test." in name or ".spec." in name


def _needles(path: str, basename_count: Dict[str, int]) -> List[str]:
    p = PurePosixPath(path)
    found = [path]
    if len(p.parts) > 2:
        found.append("/".join(p.parts[-2:]))
    if basename_count.get(p.name, 0) <= 1 and len(p.parts) > 1:
        found.append(p.name)
    return found


def mirror_hints(repo: Path, diff: BranchDiff) -> "List[Tuple[str, str]] | str":
    """``(code path, doc)`` for each Markdown file the diff left alone that names a changed code file."""
    files = branch_diff.tracked(repo)
    if files is None:
        return "git ls-files failed"
    changed = set(diff.paths)
    code = [p for p in diff.paths if PurePosixPath(p).suffix.lower() in CODE_SUFFIXES]
    if not code:
        return []
    basename_count: Dict[str, int] = {}
    for f in set(files) | changed:
        name = PurePosixPath(f).name
        basename_count[name] = basename_count.get(name, 0) + 1
    hints: List[Tuple[str, str]] = []
    for doc in sorted(f for f in files if f.lower().endswith(".md") and f not in changed):
        try:
            text = (repo / doc).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for path in code:
            if any(n in text for n in _needles(path, basename_count)):
                hints.append((path, doc))
    return sorted(hints)


def defined_names(lines: List[str], suffix: str) -> List[str]:
    """Top-level function names defined in `lines` for a Python or JavaScript `suffix`."""
    names: List[str] = []
    for line in lines:
        if suffix in PY_SUFFIXES:
            m = _PY_DEF.match(line)
            name = m.group(1) if m else None
        elif suffix in JS_SUFFIXES:
            m = _JS_DEF.match(line)
            name = (m.group(1) or m.group(2)) if m else None
        else:
            name = None
        if name and not _skip_name(name):
            names.append(name)
    return names


def _skip_name(name: str) -> bool:
    return name.lower() in _COMMON_NAMES or name.startswith("test") or (name.startswith("__") and name.endswith("__"))


def _grep_pattern(names: List[str], python: bool) -> str:
    alt = "|".join(re.escape(n).replace("\\$", "[$]") for n in sorted(set(names)))
    if python:
        return rf"^(async[[:space:]]+)?def[[:space:]]+({alt})[[:space:]]*\("
    return (rf"^(export[[:space:]]+(default[[:space:]]+)?)?((async[[:space:]]+)?function[[:space:]]*\*?[[:space:]]*({alt})"
            rf"[[:space:]]*\(|(const|let|var)[[:space:]]+({alt})[[:space:]]*=)")


def _grep_defs(repo: Path, names: List[str], suffixes: Set[str]) -> "Dict[str, List[str]] | str":
    """``{name: ['path:line', ...]}`` for every top-level definition of `names` in tracked or untracked files."""
    globs = [f"*{s}" for s in sorted(suffixes)]
    res = git_run.run_git(["-C", str(repo), "grep", "--untracked", "-n", "-E",
                           _grep_pattern(names, suffixes == PY_SUFFIXES), "--", *globs], timeout=GREP_TIMEOUT_S)
    if res.returncode not in (0, 1):
        return f"git grep failed ({res.returncode})"
    found: Dict[str, List[str]] = {}
    for row in res.stdout.splitlines():
        path, _, rest = row.partition(":")
        lineno, _, text = rest.partition(":")
        for name in defined_names([text], PurePosixPath(path).suffix.lower()):
            found.setdefault(name, []).append(f"{path}:{lineno}")
    return found


def dup_names(repo: Path, diff: BranchDiff) -> "List[Tuple[str, str, str]] | str":
    """``(name, new path, existing path:line)`` for each newly defined function already defined elsewhere."""
    added: Dict[str, List[Tuple[str, str]]] = {"py": [], "js": []}
    for path, lines in diff.added.items():
        suffix = PurePosixPath(path).suffix.lower()
        if _is_test(path) or suffix not in PY_SUFFIXES | JS_SUFFIXES:
            continue
        before = set(defined_names((branch_diff.show(repo, diff.base, path) or "").splitlines(), suffix))
        family = "py" if suffix in PY_SUFFIXES else "js"
        added[family] += [(name, path) for name in defined_names([row.text for row in lines], suffix) if name not in before]
    dups: List[Tuple[str, str, str]] = []
    for family, suffixes in (("py", PY_SUFFIXES), ("js", JS_SUFFIXES)):
        if not added[family]:
            continue
        existing = _grep_defs(repo, [n for n, _ in added[family]], suffixes)
        if isinstance(existing, str):
            return existing
        for name, path in added[family]:
            for where in existing.get(name, []):
                other = where.rpartition(":")[0]
                if other != path and not _is_test(other):
                    dups.append((name, path, where))
    return sorted(set(dups))


def q4_state(repo: Path, base: Optional[str] = None) -> Tuple[str, List[Tuple[str, str]], str]:
    """``(yes|no|unknown, edits, reason)`` -- the one answer `pr_body/check.py` holds a PR's line to."""
    diff = branch_diff.read(repo, base)
    if isinstance(diff, str):
        return "unknown", [], diff
    result = vendored_edits(repo, diff)
    if isinstance(result, str):
        return "unknown", [], result
    return ("yes" if result.edits else "no"), result.edits, ""
