"""Scoring of the rendered tells: COMP-19 to COMP-25 and TYPE-08.

Pure: reads one screen's `metrics.tells` (`page_js.py`), `metrics.feedback`, `metrics.states` (`state_walk.py`) and
`metrics.rows` (`row_walk.py`) and returns the `(value, evidence items, unmeasured reason)` triple `evaluate.py`'s derived metrics return. `evaluate.py`
owns the `n/a` convention, so its prefix is passed in.

A finding is a fact whatever else is unknown. A clean count is a pass only when everything that could have changed it
was read; a state nobody reached is `unmeasured`, never a pass. stdlib only.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # skills/_lib, as evaluate.py does
from design_lint.colormath import parse_color  # noqa: E402

Derived = Tuple[Optional[float], List[object], Optional[str]]

# One rgb step per channel of slack: the measured ink is composited and rounded, the spec token is a literal.
ACCENT_TOLERANCE = 3.0
ACCENT_TOKENS = ("colors.accent", "colors.accent-text", "colors.accent-fill")


def _tells(m: dict, *keys: str) -> Tuple[Optional[dict], Optional[str]]:
    section = m.get("tells")
    if not isinstance(section, dict):
        return None, "tells not read on this screen (measured before the rule existed)"
    if section.get("error"):
        return None, f"section tells: {section['error']}"
    missing = [k for k in keys if section.get(k) is None]
    return (None, f"tells.{missing[0]} missing") if missing else (section, None)


def extra_primaries(m: dict, not_applicable: str) -> Derived:
    """COMP-19: filled buttons past the first, in the view that has the most. A dialog is its own view."""
    t, why = _tells(m, "views")
    if t is None:
        return None, [], why
    crowded = [v for v in t["views"] if v["filled"] > 1]
    if crowded:
        items = [{"sel": i["sel"], "text": i["label"], "why": f"{v['filled']} filled in {v['view']}"} for v in crowded for i in v["items"]]
        return float(max(v["filled"] for v in crowded) - 1), items, None
    unsure = [v for v in t["views"] if v["unread"] and v["filled"] + v["unread"] > 1]
    if unsure:
        return None, [], f"{unsure[0]['unread']} button(s) in {unsure[0]['view']} are painted with an image or gradient: whether they compete is not confirmed"
    if not any(v["filled"] or v["unread"] for v in t["views"]):
        return None, [], f"{not_applicable}: no filled button"
    return 0.0, [], None


def chip_dense_lists(m: dict, min_rows: int, share: float, not_applicable: str) -> Derived:
    """COMP-20: lists of `min_rows` rows or more where over `share` of the rows carry a chip."""
    t, why = _tells(m, "chip_lists", "chip_list_count")
    if t is None:
        return None, [], why
    judged = [l for l in t["chip_lists"] if l["rows"] >= min_rows]
    dense = [l for l in judged if not l["busy"] and l["chipped"] > share * l["rows"]]
    if dense:
        return float(len(dense)), [{"sel": l["sel"], "text": l["sample"], "why": f"{l['chipped']} of {l['rows']} rows carry a chip"} for l in dense], None
    busy = [l for l in judged if l["busy"]]
    if busy:
        return None, [], f"{busy[0]['sel']} was still loading: its rows are not confirmed"
    if t["chip_list_count"] > len(t["chip_lists"]):
        return None, [], "more lists on this screen than the reading keeps: the rest were not checked"
    if not judged:
        return None, [], f"{not_applicable}: no list of {min_rows} rows or more"
    return 0.0, [], None


def eyebrows(m: dict, specs: Dict[str, Dict[str, str]], not_applicable: str) -> Derived:
    """TYPE-08: a short label directly above a larger heading, in capitals, wide tracking or the accent colour.

    The accent is either theme's: an app that kept its own theme draws the other one's accent, and it is as much a tell."""
    read, why = _tells(m, "heading_labels", "heading_label_count")
    if read is None:
        return None, [], why
    accents = [c[:3] for c in (parse_color(t[k], t) for t in specs.values() for k in ACCENT_TOKENS if t.get(k)) if c is not None]
    bad: List[object] = []
    unread: List[str] = []
    for lab in read["heading_labels"]:
        via, ink = list(lab["via"]), parse_color(str(lab["color"]), {}) if lab["color"] else None
        if ink is not None and any(max(abs(ink[i] - a[i]) for i in range(3)) <= ACCENT_TOLERANCE for a in accents):
            via.append("accent colour")
        if via:
            bad.append({"sel": lab["sel"], "text": lab["text"], "why": f"{', '.join(via)} at {lab['px']}px over a {lab['heading_px']}px heading"})
        elif ink is None:
            unread.append(f"the colour of {lab['sel']} above a heading could not be read")
        elif not accents:
            unread.append("spec accent token unavailable")
    if bad:
        return float(len(bad)), bad, None
    if unread:
        return None, [], unread[0]
    if read["heading_label_count"] > len(read["heading_labels"]):
        return None, [], "more labels above headings than the reading keeps: the rest were not checked"
    if not read["heading_labels"]:
        return None, [], f"{not_applicable}: no short label above a heading"
    return 0.0, [], None


def driven_state(m: dict, state: str, ctx: dict, not_applicable: str) -> Derived:
    """COMP-21 / COMP-22: the tab's `loading` or `error` state shows words. Read on the leg that drove it, n/a on the others."""
    driven = m.get("states")
    if not isinstance(driven, dict):
        where = (ctx.get("state_screens") or {}).get(str(ctx.get("view")))
        if where:
            return None, [], f"{not_applicable}: driven on {where}"
        return None, [], f"the {state} state was not reached (only a synthetic run drives it)"
    got = driven.get(state)
    if not isinstance(got, dict) or got.get("reached") is not True:
        why = got.get("reason") if isinstance(got, dict) else None
        return None, [], f"the {state} state was not reached: {why or 'no reading'}"
    if got.get("static") is True:
        return None, [], f"{not_applicable}: the view shows no data of its own"
    if got.get("shown") is True:
        return 0.0, [], None
    if got.get("shown") is False:
        return 1.0, [{"sel": got.get("sel") or "the view", "text": str(ctx.get("view")), "why": got.get("why")}], None
    return None, [], f"the {state} state was reached, its words were not read"


def wordless_empty(m: dict, ctx: dict, not_applicable: str) -> Derived:
    """COMP-23: an empty-state block that shows no words. A tab whose empty state no screen showed is not confirmed."""
    fb = m.get("feedback")
    if not isinstance(fb, dict) or fb.get("error"):
        return None, [], f"section feedback: {fb.get('error') if isinstance(fb, dict) else 'missing'}"
    total, bare = fb.get("empty_state_count"), fb.get("empty_states_wordless")
    if total is None or bare is None:
        return None, [], "feedback.empty_states_wordless missing (measured before the rule existed)"
    if total:
        return float(len(bare)), list(bare), None
    if str(ctx.get("view")) in (ctx.get("empty_views") or ()):
        return None, [], f"{not_applicable}: its empty state was read on another screen"
    return None, [], "the empty state was not reached: this tab holds data on every screen walked"


def row_state(m: dict, state: str, bad: Tuple[str, ...], not_applicable: str) -> Derived:
    """COMP-24 (`hover`) / COMP-25 (`open`): lists whose row shows one of the `bad` states. One row per list is read."""
    read = m.get("rows")
    if not isinstance(read, dict):
        return None, [], "rows not read on this screen (measured before the rule existed)"
    if read.get("error"):
        return None, [], str(read["error"])
    lists = read.get("lists") or []
    found = [l for l in lists if l[state]["state"] in bad]
    if found:
        return float(len(found)), [{"sel": f"{l['sel']} > {l['row']}", "why": l[state].get("why")} for l in found], None
    unread = [l for l in lists if l[state]["state"] == "unread"]
    if unread:
        return None, [], f"{unread[0]['sel']}: {unread[0][state].get('why')}"
    if read.get("count", 0) > len(lists):
        return None, [], f"{read['count']} lists on this screen, {len(lists)} read: the rest were not checked"
    if all(l[state]["state"] == "na" for l in lists):
        return None, [], f"{not_applicable}: " + ("no row keeps an open state" if lists else "no list of rows that open or do something")
    return 0.0, [], None


def run_context(screens: List[dict]) -> Dict[str, object]:
    """What the per-screen rules need from the whole run: where each tab's states were driven, and which tabs showed an empty block."""
    driven: Dict[str, str] = {}
    empty = set()
    for s in screens:
        m = s.get("metrics") if isinstance(s, dict) and s.get("kind") == "tab" and s.get("status") == "ok" else None
        if not isinstance(m, dict):
            continue
        if isinstance(m.get("states"), dict):
            driven.setdefault(str(s.get("view")), str(s.get("id")))
        fb = m.get("feedback")
        if isinstance(fb, dict) and fb.get("empty_state_count") and fb.get("empty_states_wordless") is not None:
            empty.add(str(s.get("view")))
    return {"state_screens": driven, "empty_views": empty}
