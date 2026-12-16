"""What `/design-sync` files from the `contracts` and `vendored` lenses, given the repo's own gate.

A repo that runs project-scaffolding's design lint stage is stopped by the change
that adds a contract finding or edits a vendored copy, so filing it again is
noise. The stage blocks less than the two lenses report, and only what it blocks
is dropped here: `spec-contrast` and `accepted-exception` rows, declared
`[vendored_forks]` and copies that are only behind the scaffold stay filed.

`design_lint vendored` calls a behind copy and an edited copy both `FORKED`; the
scaffold's git history tells them apart.

The gate is one of `blocks`, `off` or `unknown`, and only `blocks` drops
anything. What cannot be established is filed and says so.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .files import find_vendored_root
from .vendored import _SPRITE_SYMBOL_RE, REF_DIRS

# Sibling top-level modules in skills/_lib, reached as `files.py` reaches them.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import git_run  # noqa: E402
import ux_surface  # noqa: E402
from fleet_core import fleet_toml  # noqa: E402

GATE_BLOCKS, GATE_OFF, GATE_UNKNOWN = "blocks", "off", "unknown"

#: Contract rows the stage prints and never counts.
REPORT_ONLY = frozenset({"spec-contrast", "accepted-exception"})
_STAGE = "design_lint_ratchet"
_DEFAULT_BASELINE = ".ratchets/design-lint.json"
# Where an adopter from before `.ratchets/` kept it; the stage moves it on its next run.
_LEGACY_BASELINE = ".design-lint-ratchet-baseline.json"
_GIT_TIMEOUT_S = 60


class _Unconfirmed(RuntimeError):
    """Git or the filesystem could not say whether a copy is behind or edited."""


def gate_state(root: Path, surface: str) -> Tuple[str, str]:
    """(`blocks` | `off` | `unknown`, why) for the stage in `root`.

    `blocks` needs what the stage itself needs to fail a change: enabled, a
    design spec that applies on this surface, and a baseline to compare with.
    """
    data, error = fleet_toml.load_checked(root)
    if error:
        return GATE_UNKNOWN, f".fleet.toml could not be read: {error}"
    table = (data or {}).get(_STAGE)
    if table is None:
        return GATE_OFF, f"no [{_STAGE}] in .fleet.toml"
    enabled = table.get("enabled", False) if isinstance(table, dict) else None
    if not isinstance(enabled, bool):
        return GATE_UNKNOWN, f"[{_STAGE}] is not a table with a true/false `enabled`"
    if not enabled:
        return GATE_OFF, f"[{_STAGE}] is not enabled"
    try:
        claude_md = root / "CLAUDE.md"
        text = claude_md.read_text(encoding="utf-8", errors="replace") if claude_md.is_file() else ""
    except OSError as exc:
        return GATE_UNKNOWN, f"CLAUDE.md could not be read: {exc}"
    block = ux_surface.parse_ux_surface_block(text)
    if not (block and block["spec_applies"]):
        return GATE_OFF, "enabled, but no design spec applies, so the stage passes without linting"
    stage_surface = ux_surface.repo_spec_kind(root)
    if stage_surface != surface:
        return GATE_UNKNOWN, f"the stage lints the {stage_surface} surface, this run lints {surface}"
    baseline = table.get("baseline", _DEFAULT_BASELINE)
    if not isinstance(baseline, str) or not baseline:
        return GATE_UNKNOWN, f"[{_STAGE}] baseline is not a path"
    if baseline == _LEGACY_BASELINE:
        baseline = _DEFAULT_BASELINE
    candidates = [baseline, _LEGACY_BASELINE] if baseline == _DEFAULT_BASELINE else [baseline]
    if not any((root / name).is_file() for name in candidates):
        return GATE_UNKNOWN, f"enabled, but the baseline {baseline} is missing"
    return GATE_BLOCKS, "the design lint gate stage blocks new contract findings and edited vendored copies"


def _git(repo: Path, *args: str) -> bytes:
    try:
        out = git_run.run_git_bytes(["-C", str(repo), "-c", "core.quotepath=off", *args], timeout=_GIT_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        raise _Unconfirmed(f"git {args[0]} in {repo.name} could not run: {exc}") from exc
    if out.returncode != 0:
        raise _Unconfirmed(f"git {args[0]} in {repo.name} exited {out.returncode}")
    return out.stdout


def _lf(data: bytes) -> bytes:
    return data if b"\0" in data else data.replace(b"\r\n", b"\n")


def _published_versions(scaffold: Path, path: str) -> List[bytes]:
    """Every content the scaffold ever committed at `path`, on any ref."""
    log = _git(scaffold, "log", "--all", "--no-renames", "--raw", "--no-abbrev", "--format=", "--", path)
    blobs = {parts[3] for parts in (line.split() for line in log.decode("utf-8", "replace").splitlines())
             if len(parts) > 4 and parts[0].startswith(":") and set(parts[3]) != {"0"}}
    if not blobs:
        raise _Unconfirmed(f"{scaffold.name} has no history for {path}")
    return [_lf(_git(scaffold, "cat-file", "blob", blob)) for blob in sorted(blobs)]


def _was_published(app: bytes, versions: List[bytes], name: str) -> bool:
    """True when the app's content is a committed scaffold version.

    The icon sprite may be trimmed per app, so each of its symbols is looked up
    instead of the whole file; a symbol the scaffold never had is the app's own.
    """
    if app in versions:
        return True
    if name != "icons-sprite.html":
        return False
    mine = {m.group(1): m.group(0) for m in _SPRITE_SYMBOL_RE.finditer(app.decode("utf-8", "replace"))}
    theirs: Dict[str, set] = {}
    for version in versions:
        for m in _SPRITE_SYMBOL_RE.finditer(version.decode("utf-8", "replace")):
            theirs.setdefault(m.group(1), set()).add(m.group(0))
    return bool(mine) and all(body in theirs[sid] for sid, body in mine.items() if sid in theirs)


def _declared_forks(root: Path) -> List[str]:
    """Scaffold paths `[vendored_forks]` declares with a reason."""
    table = (fleet_toml.load(root) or {}).get("vendored_forks")
    if not isinstance(table, dict):
        return []
    return [str(entry["src"]).strip("/") for entry in table.values()
            if isinstance(entry, dict) and entry.get("src") and entry.get("reason")]


def _copy_state(root: Path, scaffold: Path, app_file: Path, ref: str, verdict: str) -> Optional[str]:
    """`behind` for a copy the stage lets through; None when the stage blocks it."""
    if verdict == "MISSING":
        had = _git(root, "log", "-1", "--format=%H", "--", app_file.relative_to(root).as_posix()).strip()
        return None if had else "behind"
    try:
        app = _lf(app_file.read_bytes())
    except OSError as exc:
        raise _Unconfirmed(f"cannot read {app_file.name}: {exc}") from exc
    if _was_published(app, _published_versions(scaffold, ref), app_file.name):
        return "behind"
    if _git(scaffold, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise _Unconfirmed(f"{scaffold.name} is a shallow clone, so an older version cannot be ruled out")
    return None


def _vendored_to_file(root: Path, scaffold: Path, surface: str, report: Dict, gate: str) -> List[Dict[str, str]]:
    app_dir = find_vendored_root(root)
    forks = _declared_forks(root)
    rows: List[Dict[str, str]] = []
    for comp, entry in sorted(report.get("components", {}).items()):
        if entry.get("status") != "FORKED":
            continue
        for name, verdict in sorted(entry.get("files", {}).items()):
            if verdict not in ("FORKED", "MISSING"):
                continue
            why: Optional[str] = verdict.lower()
            ref = f"{REF_DIRS.get(surface, REF_DIRS['web-app'])}/{comp}/{name}"
            if gate == GATE_BLOCKS:
                if any(ref == fork or ref.startswith(f"{fork}/") for fork in forks):
                    why = "declared-fork"
                else:
                    try:
                        why = _copy_state(root, scaffold, app_dir / comp / name, ref, verdict)
                    except _Unconfirmed as exc:
                        why = f"unconfirmed: {exc}"
            if why is not None:
                rows.append({"component": comp, "file": name, "why": why})
    return rows


def filing(root: Path, scaffold: Path, surface: str, checks: List[dict], report: Dict) -> Dict[str, object]:
    """The `filing` section of `design_lint all`: exactly what to file from two lenses.

    `checks` is the `contracts` section, after accepted exceptions; `report` is
    the `vendored` section. Both are left as they are.
    """
    gate, reason = gate_state(root, surface)
    contracts = [row for row in checks
                 if row.get("status") in ("WARN", "FAIL") and (gate != GATE_BLOCKS or row.get("id") in REPORT_ONLY)]
    out: Dict[str, object] = {
        "gate": gate,
        "reason": reason,
        "contracts": contracts,
        "vendored": _vendored_to_file(root, scaffold, surface, report, gate),
    }
    if "error" in report:
        out["vendored_error"] = report["error"]
    return out
