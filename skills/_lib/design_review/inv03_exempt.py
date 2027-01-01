"""INV-03's exception list: app-owned button shapes the scaffold decided to leave alone.

project-scaffolding's vendored button README sorts every bespoke `<button>` into three buckets; the third is
"no component covers it", and a shape that lives in one app stays app-owned. Nothing in that app can clear such
a control, so without a list INV-03 keeps naming it and the app's finding never closes.

An entry names a shape, the one app that owns it and the control keys the capture gives it (`<tag>#<id>`,
else `<tag>.<first class>`, else `<tag>[role=<role>]`). A control is exempt only when both its app and its key match, so the same class in a second
app stays divergent and reopens the decision (`reopened_by`). The table in docs/skills/design-review-core.md is the
readable record of this list; tests/unit/design_checks/test_design_inventory.py fails when the two disagree.

stdlib only.
"""
from __future__ import annotations

from typing import Dict, List, NamedTuple, Optional, Tuple


class ExemptShape(NamedTuple):
    shape: str
    app: str
    keys: Tuple[str, ...]


def _both_editions(shape: str, *keys: str) -> Tuple[ExemptShape, ExemptShape]:
    """One listing each for app-launcher and its -lite edition, which the button README counts as one app."""
    return ExemptShape(shape, "app-launcher", keys), ExemptShape(shape, "app-launcher-lite", keys)


EXEMPT_SHAPES: Tuple[ExemptShape, ...] = (
    ExemptShape("data row", "folder-explorer", ("button.tree-main", "button.list-row", "button.result-row")),
    ExemptShape("stat tile", "folder-explorer", ("button.stat",)),
    ExemptShape("scope pill", "folder-explorer", ("button#scopePill", "button.reference-pill")),
    ExemptShape("readout that opens a sheet", "app-launcher", ("button.cpu-reading", "button.usage-meter")),
    ExemptShape("combobox trigger with per-option notes", "app-launcher", ("button.model-combo-trigger",)),
    ExemptShape("jump-to-latest pill", "app-launcher", ("button#chatLatest",)),
    ExemptShape("hero record toggle", "voice-transcriber", ("button#recordBtn",)),
    ExemptShape("date quick-pick tile", "task-os", ("button.snooze-opt",)),
    *_both_editions("combobox option", "button[role=option]"),
    *_both_editions("on-screen key pad", "button.key-btn"),
    *_both_editions("answer option", "button.tr-ask-opt"),
    *_both_editions("drill row or card heading", "button#appsScanRow", "button#otherPortsRow", "button#jobsAgendaOpen", "button.tr-edited-head"),
    *_both_editions("data row", "button.tr-edited-row"),
    *_both_editions("status chip as trailing link", "button.jobs-run-btn"),
    *_both_editions("file chip", "button.tr-file-chip"),
    ExemptShape("readout that opens a sheet", "app-launcher-lite", ("button.cpu-reading",)),
    ExemptShape("combobox trigger with per-option notes", "app-launcher-lite", ("button.model-combo-trigger",)),
    ExemptShape("model picker trigger", "app-launcher-lite", ("button#teamOsModelBtn", "button#codingPresetBtn")),
    ExemptShape("model picker trigger", "app-launcher", ("button#codingModelBtn", "button#lifeOsModelBtn", "button#codingPresetBtn")),
    ExemptShape("answer option", "facilitation-suite", ("button.tile", "button.play-scale-btn", "button.play-choice-btn")),
    ExemptShape("slide thumbnail or tile", "facilitation-suite", ("button.p-thumb", "button.pdf-tile")),
    ExemptShape("data row", "facilitation-suite", ("button.r-msg",)),
    ExemptShape("map pin", "facilitation-suite", ("button.mp-pin",)),
    ExemptShape("data row", "github-copilot-usage", ("button.mix-row",)),
    # term-app-exempt: the capture target name the exemption matches on, so it cannot be reworded
    ExemptShape("data row", "home-automation", ("button.net-device-name", "button.net-wifi-row-name")),
    # term-app-exempt: the capture target name the exemption matches on, so it cannot be reworded
    ExemptShape("push to talk", "home-automation", ("button.ha-mic-btn",)),
    ExemptShape("stat tile", "local-llm-hub", ("button.cld-counter",)),
    ExemptShape("data row", "semantic-workbench", ("button.def-row",)),
    ExemptShape("picker option", "task-os", ("button.parent-opt",)),
    ExemptShape("data row", "task-os", ("button.prop-row", "div.trow-main")),
    ExemptShape("filter pill", "task-os", ("button.filter-pill",)),
    ExemptShape("breadcrumb", "task-os", ("button.drawer-crumbs",)),
    ExemptShape("drag card", "task-os", ("button.prep-card",)),
    ExemptShape("step rail", "task-os", ("button.prep-rail-step",)),
    ExemptShape("editor tap", "task-os", ("div.markdown",)),
    ExemptShape("data row", "voice-transcriber", ("button.history-main",)),
)


def exempt_shape(app: str, key: str) -> Optional[str]:
    """The listed shape this control is, or None when it is not exempt (a listed key in another app is not)."""
    for s in EXEMPT_SHAPES:
        if s.app == app and key in s.keys:
            return s.shape
    return None


def reopened_by(app: str, key: str) -> Optional[ExemptShape]:
    """The listing a bespoke control reopens: a listed key found in an app the list does not name."""
    for s in EXEMPT_SHAPES:
        if s.app != app and key in s.keys:
            return s
    return None


def exempt_rows(tally: Dict[Tuple[str, str], int]) -> List[dict]:
    """`{shape, app, count}` rows, sorted, from a `(shape, app) -> controls` tally."""
    return [{"shape": shape, "app": app, "count": n} for (shape, app), n in sorted(tally.items())]
