"""LAYOUT-12, -13 and -14 scoring: uneven stacked gaps, a key/value list's wide key column, and crowded controls.

Pure: reads one screen's `metrics.spacing` (written by `measure_js_spacing.MEASURE_JS_SPACING`) and returns the
`(value, evidence items, unmeasured reason)` triple `evaluate.py`'s derived metrics return. `evaluate.py` owns the
`n/a` convention, so its prefix is passed in rather than re-spelled here.

A finding is a fact whatever else is unknown. A clean count is a pass only when something was actually read: a scan
that stopped at its container bound, or a key/value list whose text boxes could not be read, is `unmeasured`
(not confirmed), never a pass. A screen with no stacked pair, or no key/value list, has nothing to judge: n/a.

stdlib only.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Tuple

Derived = Tuple[Optional[float], List[object], Optional[str]]


def _spacing(m: dict) -> Tuple[Optional[dict], Optional[str]]:
    sp = m.get("spacing")
    if not isinstance(sp, dict):
        return None, "spacing not read on this screen"
    if sp.get("error"):
        return None, f"section spacing: {sp['error']}"
    return sp, None


def _count(sp: dict, key: str) -> Optional[int]:
    v = sp.get(key)
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def stack_gaps(m: dict, not_applicable: str) -> Derived:
    """LAYOUT-12: stacked siblings with a 0px gap against a card, or a gap over `spacing.lg` with no heading."""
    sp, why = _spacing(m)
    if sp is None:
        return None, [], why
    bad, pairs = _count(sp, "stack_gap_bad_count"), _count(sp, "stack_pairs_read")
    if bad is None or pairs is None:
        return None, [], "spacing.stack_gap_bad_count missing: the stacked gaps were not read"
    if bad:
        return float(bad), list(sp.get("stack_gap_bad") or []), None
    if sp.get("stack_scan_truncated") is not False:
        return None, [], "the stacked-gap scan stopped at its container bound (or did not record whether it did): gaps past it were not checked"
    if not pairs:
        return None, [], f"{not_applicable}: no stacked siblings read"
    return 0.0, [], None


def kv_wide(m: dict, not_applicable: str) -> Derived:
    """LAYOUT-13: key/value lists whose smallest key-text-to-value-text distance is over `spacing.md`."""
    sp, why = _spacing(m)
    if sp is None:
        return None, [], why
    bad, lists = _count(sp, "kv_wide_count"), _count(sp, "kv_lists_read")
    if bad is None or lists is None:
        return None, [], "spacing.kv_wide_count missing: the key/value lists were not read"
    if bad:
        return float(bad), list(sp.get("kv_wide") or []), None
    if sp.get("kv_unread_lists"):
        return None, [], f"{sp['kv_unread_lists']} key/value list(s) had a cell whose text could not be measured: their key column is not confirmed"
    if sp.get("kv_scan_truncated") is not False:
        return None, [], "the key/value scan stopped at its container bound (or did not record whether it did): lists past it were not checked"
    if not lists:
        return None, [], f"{not_applicable}: no key/value list of three rows or more"
    return 0.0, [], None


def tight_controls(m: dict, not_applicable: str) -> Derived:
    """LAYOUT-14: neighbouring controls with a visible shape closer than `spacing.gutter`."""
    sp, why = _spacing(m)
    if sp is None:
        return None, [], why
    bad, pairs = _count(sp, "tight_controls_count"), _count(sp, "control_pairs_read")
    if bad is None or pairs is None:
        return None, [], "spacing.tight_controls_count missing: the control pairs were not read"
    if bad:
        return float(bad), list(sp.get("tight_controls") or []), None
    if sp.get("control_scan_truncated") is not False:
        return None, [], "the control scan stopped at its bound (or did not record whether it did): controls past it were not checked"
    if not pairs:
        return None, [], f"{not_applicable}: no two neighbouring controls with a visible shape"
    return 0.0, [], None


def derived(not_applicable: str) -> Dict[str, Callable[..., Derived]]:
    """This module's rules as `evaluate`'s derived metrics, keyed by metric path."""
    rules = {"spacing.stack_gap_violations": stack_gaps, "spacing.kv_wide_violations": kv_wide,
             "spacing.tight_control_violations": tight_controls}
    return {path: lambda m, rule, ctx, score=score: score(m, not_applicable) for path, score in rules.items()}
