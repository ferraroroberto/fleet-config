"""The spec's text styles, read from the front matter for both legs.

`design_lint` (`type-style`) and `design_review` (`TYPE-10`) judge a text
against the same styles, so they are built once here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional

ROOT_PX = 16
_LENGTH_RE = re.compile(r"(\d*\.?\d+)(px|rem)")
_ROLE_KEY_RE = re.compile(r"typography\.([\w-]+)\.fontSize(Outgoing)?")
# Where a size counts: Footnote is mono code only, and the tab label's outgoing
# size was the nav tabs' alone.
CODE_ONLY, TAB_ONLY = "code", "tab"


@dataclass(frozen=True)
class TextStyle:
    """One size of one role; `ratio` and `weight` are None where the spec names none."""

    role: str
    px: float
    ratio: Optional[float]
    weight: Optional[int]
    only: str = ""


def length_px(value: str) -> Optional[float]:
    """A `px` or `rem` length in px at the 16px root, else None."""
    m = _LENGTH_RE.fullmatch(value)
    return float(m.group(1)) * (ROOT_PX if m.group(2) == "rem" else 1) if m else None


def _number(value: Optional[str]) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def spec_styles(spec: Dict[str, str]) -> List[TextStyle]:
    """Every style of the spec: each role at its size and its outgoing size, which keeps
    the role's line height and weight until the rollout closes, plus a component that
    draws a role at a weight of its own."""
    styles: List[TextStyle] = []
    for key, value in spec.items():
        m = _ROLE_KEY_RE.fullmatch(key)
        px = length_px(value) if m else None
        if not m or px is None:
            continue
        role, outgoing = m.group(1), bool(m.group(2))
        only = CODE_ONLY if role == "footnote" else TAB_ONLY if role == "tab-label" and outgoing else ""
        weight = _number(spec.get(f"typography.{role}.fontWeight"))
        styles.append(TextStyle(role, px, _number(spec.get(f"typography.{role}.lineHeight")),
                                int(weight) if weight is not None else None, only))
    for key, value in spec.items():
        if not key.endswith(".itemWeight"):
            continue
        component = key[: -len(".itemWeight")]
        role = spec.get(f"{component}.itemTypography", "").strip("{}").removeprefix("typography.")
        weight = _number(value)
        styles += [TextStyle(component.removeprefix("components."), s.px, s.ratio, int(weight), s.only)
                   for s in list(styles) if s.role == role and weight is not None]
    return styles
