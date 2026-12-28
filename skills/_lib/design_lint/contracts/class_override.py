"""The `vendored-class-override` contract: app CSS never restyles a vendored component's own class.

The class list is read from the app's own `_vendored/` CSS, so a new component
is covered the day it is vendored. A finding is an app rule that applies to a
component's class everywhere: every class in its selector belongs to that
component, and it sets a real property. What an app may still do passes: set a
custom property (the component's knobs), style one instance through its own
class or id, place one component inside another, and add a state (`:empty`,
`[hidden]`) or an element type the component does not style itself.

One row per file, naming every stray and stating no total, so a gate baseline
held to the row's words sees one stray swapped for another.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

from ..exemptions import exemptions
from ..files import is_third_party, read_text, rel, vendored_components
from ._ctx import _ContractsCtx, _file_row, _result
from ._decls import declarations, split

RULE = "vendored-class-override"

# The app's own shell: the nav only reserves room at its foot, and the desktop measure is the app's to set.
_APP_CLASSES = frozenset({"app"})
_CLASS_RE = re.compile(r"\.(-?[A-Za-z_][\w-]*)")
_TAG_RE = re.compile(r"[A-Za-z][\w-]*")
_THEME_RE = re.compile(r"(?:html|:root)?(?::not\(\[data-theme[^\]]*\]\)|\[data-theme[^\]]*\])|html|:root")
_ELEMENT_RE = re.compile(r"::[\w-]+(?:\([^()]*\))?")
_COMBINATOR_RE = re.compile(r"\s*[>+~]\s*|\s+")


class _Compound(NamedTuple):
    tag: str
    classes: Tuple[str, ...]
    qualified: bool  # carries an id, an attribute or a pseudo-class


def _compounds(part: str) -> List[_Compound]:
    """The compounds of one selector, without the theme scope in front."""
    held: List[str] = []

    def hold(m: "re.Match[str]") -> str:
        held.append(m.group(0))
        return ":q"

    # Arguments and attribute values hold spaces and classes that are not this selector's own.
    text = part.strip()
    first = _COMBINATOR_RE.split(text, maxsplit=1)
    if len(first) == 2 and _THEME_RE.fullmatch(first[0]):
        text = first[1]
    text = re.sub(r"\[[^\]]*\]", hold, text)
    while re.search(r":[\w-]+\([^()]*\)", text):
        text = re.sub(r":[\w-]+\([^()]*\)", hold, text)
    out = []
    for raw in _COMBINATOR_RE.split(text):
        bare = _ELEMENT_RE.sub("", raw)
        tag = _TAG_RE.match(bare)
        out.append(_Compound(tag.group(0).lower() if tag else "", tuple(_CLASS_RE.findall(bare)),
                             ":" in bare or "#" in bare))
    return out


def _selectors(text: str) -> List[Tuple[int, str, str, List[_Compound]]]:
    """`(line, property, selector, compounds)` for every declaration, one entry per selector in its list."""
    return [(d.line, d.prop, part, _compounds(part))
            for d in declarations(text) if d.selector
            for part in split(d.selector, ",")]


class _Vendored(NamedTuple):
    owners: Dict[str, Set[str]]    # class -> the components that own it
    tags: Dict[str, Set[str]]      # class -> the element types its CSS names it on
    partners: Dict[str, Set[str]]  # class -> the classes its CSS writes on the same element


def _vendored_classes(vendored_root: Path) -> _Vendored:
    """The classes the vendored CSS defines.

    A component owns a class it styles alone. A class it styles only together
    with another is its own when the name starts like the component's:
    `.card.settings-group` gives settings-group that class, never `.card`.
    """
    owners: Dict[str, Set[str]] = {}
    tags: Dict[str, Set[str]] = {}
    partners: Dict[str, Set[str]] = {}
    for name, folder in vendored_components(vendored_root).items():
        stem = name.split("-")[0]
        for path in sorted(folder.rglob("*.css")):
            for _line, _prop, _part, compounds in _selectors(read_text(path)):
                subject = compounds[-1]
                for cls in subject.classes:
                    tags.setdefault(cls, set()).add(subject.tag)
                    partners.setdefault(cls, set()).update(subject.classes)
                if len(compounds) == 1 and not subject.qualified:
                    for cls in subject.classes:
                        if cls not in _APP_CLASSES and (len(subject.classes) == 1 or cls.split("-")[0] == stem):
                            owners.setdefault(cls, set()).add(name)
    return _Vendored(owners, tags, partners)


def _restyles(compounds: List[_Compound], vendored: _Vendored) -> Optional[str]:
    """The component whose class these compounds restyle everywhere, or None."""
    subject = compounds[-1]
    owned = [cls for cls in subject.classes if cls in vendored.owners]
    if not owned or any(c.qualified for c in compounds):
        return None
    if any(cls not in owned and not any(cls in vendored.partners[own] for own in owned) for cls in subject.classes):
        return None
    if subject.tag and all(subject.tag not in vendored.tags[cls] for cls in owned):
        return None
    components = set().union(*(vendored.owners[cls] for cls in owned))
    if any(not vendored.owners.get(cls, set()) & components for c in compounds[:-1] for cls in c.classes):
        return None
    return min(vendored.owners[owned[-1]])


def _file_sites(text: str, vendored: _Vendored) -> List[Tuple[int, str, str]]:
    """`(line, selector, component)` once per restyling selector in a rule."""
    found: Dict[Tuple[str, str], int] = {}
    for line, prop, part, compounds in _selectors(text):
        component = None if prop.startswith("--") else _restyles(compounds, vendored)
        if component:
            found.setdefault((" ".join(part.split()), component), line)
    return [(line, selector, component) for (selector, component), line in found.items()]


def _check_vendored_class_override(ctx: _ContractsCtx) -> List[dict]:
    if ctx.vendored_root is None:
        return [_result(RULE, "NA", "no _vendored components")]
    vendored = _vendored_classes(ctx.vendored_root)
    # A second front end may carry a byte-exact copy outside `_vendored/`; that is the component, not an override.
    copies = {read_text(p) for p in ctx.vendored_root.rglob("*.css")}
    rows: List[dict] = []
    for path in ctx.css_files:
        if is_third_party(path) or "_vendored" in path.parts:
            continue
        text, where = read_text(path), rel(ctx.root, path)
        if text in copies:
            continue
        marks = exemptions(text, "css", RULE)
        sites = [(line, f"{selector} ({component}) at {where}:{line}")
                 for line, selector, component in _file_sites(text, vendored) if line not in marks.reasons]
        row = _file_row(RULE, "app rules restyle a vendored component's own class", where, sites, marks)
        if row:
            rows.append(row)
    return rows or [_result(RULE, "PASS", "no app rule restyles a vendored component's own class")]
