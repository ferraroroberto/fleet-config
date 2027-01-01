"""TYPE-09 and TYPE-10: how many text sizes a screen draws, and which runs are no style of the spec.

The readings are `text.ui_sizes` and `text.ui_styles` of the in-page script. The styles are the
ones `design_lint`'s `type-style` reads, so both legs judge the same table.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import measure

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # skills/_lib, as design_review.rubric does
from design_lint.type_styles import CODE_ONLY, TAB_ONLY, spec_styles  # noqa: E402

Reading = Tuple[Optional[float], List[object], Optional[str]]


def sizes(m: dict, section_reason: str, not_applicable: str) -> Reading:
    """TYPE-09: how many distinct text sizes the screen draws."""
    drawn = measure.metric_value(m, "text.ui_sizes")
    if drawn is None:
        return None, [], section_reason
    if not drawn:
        return None, [], not_applicable
    items = [{"px": float(px), "runs": n} for px, n in sorted(drawn.items(), key=lambda kv: float(kv[0]))]
    return float(len(items)), items, None


def off_style(m: dict, specs: Dict[str, Dict[str, str]], section_reason: str, not_applicable: str) -> Reading:
    """TYPE-10: text runs whose size, line height and weight are no style of the spec.

    Code is not measured, so the code-only style matches nothing. A form control may keep
    the UA's `normal` line height, as the static leg allows."""
    runs = measure.metric_value(m, "text.ui_styles")
    styles = [s for s in spec_styles(specs.get("light", {})) if s.only != CODE_ONLY]
    if runs is None:
        return None, [], section_reason
    if not styles:
        return None, [], "the spec declares no text styles"
    if not runs:
        return None, [], not_applicable

    def matches(run: dict) -> bool:
        px, line = run["px"], run.get("line_px")
        for s in styles:
            if abs(s.px - px) > 0.05 or (s.only == TAB_ONLY and not run.get("tab")):
                continue
            if s.weight is not None and s.weight != run.get("weight"):
                continue
            if line is None and run.get("control"):
                return True
            if s.ratio is None or (line is not None and abs(line - s.ratio * px) <= 0.5):
                return True
        return False

    bad = [{"sel": r.get("sel"), "text": r.get("text"), "runs": r.get("count"),
            "why": f"{r['px']:g}px / {'normal' if r.get('line_px') is None else format(r['line_px'], 'g') + 'px'} / {r.get('weight')}"}
           for r in runs if not matches(r)]  # type: ignore[union-attr]
    return float(sum(int(b["runs"] or 1) for b in bad)), bad, None
