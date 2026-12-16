"""What `/design-sync` files from the `contracts` and `vendored` lenses, given the repo's own gate.

A repo that runs project-scaffolding's design lint stage is stopped by the change
that adds a contract finding or edits a vendored copy, so filing it again is
noise. The stage blocks less than the two lenses report, and only what it blocks
is dropped here: `spec-contrast` and `accepted-exception` rows, declared
`[vendored_forks]` and copies that are only behind the scaffold stay filed.

`design_lint vendored` calls a behind copy and an edited copy both `FORKED`; its
`copy_state` entry per file tells them apart (`copy_state.py`).

The gate is one of `blocks`, `off` or `unknown`, and only `blocks` drops
anything. What cannot be established is filed and says so.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .copy_state import BEHIND, UNCONFIRMED

# Sibling top-level modules in skills/_lib, reached as `files.py` reaches them.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ux_surface  # noqa: E402
from fleet_core import fleet_toml  # noqa: E402

GATE_BLOCKS, GATE_OFF, GATE_UNKNOWN = "blocks", "off", "unknown"

#: Contract rows the stage prints and never counts.
REPORT_ONLY = frozenset({"spec-contrast", "accepted-exception"})
_STAGE = "design_lint_ratchet"
_DEFAULT_BASELINE = ".ratchets/design-lint.json"
# Where an adopter from before `.ratchets/` kept it; the stage moves it on its next run.
_LEGACY_BASELINE = ".design-lint-ratchet-baseline.json"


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


def _declared_forks(root: Path) -> List[str]:
    """Scaffold paths `[vendored_forks]` declares with a reason."""
    table = (fleet_toml.load(root) or {}).get("vendored_forks")
    if not isinstance(table, dict):
        return []
    return [str(entry["src"]).strip("/") for entry in table.values()
            if isinstance(entry, dict) and entry.get("src") and entry.get("reason")]


def _vendored_to_file(root: Path, report: Dict, gate: str) -> List[Dict[str, str]]:
    forks = _declared_forks(root)
    rows: List[Dict[str, str]] = []
    for comp, entry in sorted(report.get("components", {}).items()):
        if entry.get("status") != "FORKED":
            continue
        for name, verdict in sorted(entry.get("files", {}).items()):
            if verdict not in ("FORKED", "MISSING"):
                continue
            why: Optional[str] = verdict.lower()
            if gate == GATE_BLOCKS:
                copy = entry["copy_state"][name]
                if any(copy["ref"] == fork or copy["ref"].startswith(f"{fork}/") for fork in forks):
                    why = "declared-fork"
                elif copy["state"] == BEHIND:
                    why = "behind"
                elif copy["state"] == UNCONFIRMED:
                    why = f"unconfirmed: {copy['why']}"
                else:  # edited or deleted: the stage blocks it
                    why = None
            if why is not None:
                rows.append({"component": comp, "file": name, "why": why})
    return rows


def filing(root: Path, surface: str, checks: List[dict], report: Dict) -> Dict[str, object]:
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
        "vendored": _vendored_to_file(root, report, gate),
    }
    if "error" in report:
        out["vendored_error"] = report["error"]
    return out
