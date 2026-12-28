"""Stage 1b of /design-review — how a walk opens each surface-map entry, from the map's own `walk` declaration.

Pure: turns the entries `surface_ids.read_map` returns into the ordered list of openings `map_walk.py` performs in the
browser, and says in one word why an entry cannot be opened. The convention is project-scaffolding's
`docs/ux-surface-map.md` ("How a walk opens it"): `state`, `from`, `trigger`, or `none: <reason>`.

The openings are for a target's throwaway synthetic instance only: a trigger may act on what it is pointed at. That is
also why an entry whose state the instance does not hold is never clicked: the same trigger can do the real thing in
another state (a "run" item that opens a confirmation only for a job that asks first).

Which states an instance holds comes from its launcher, one `STATES=<name>,<name>` line before `URL=`. Two need no
launcher: `initial` is the app as it opens, and `wide-window` is the same instance on the desktop leg.

Public surface:

    parse_walk(lines)              -> {state?, from?, trigger?: [css], none?}; {} when nothing is declared
    parse_states(line)             -> [name]   (a launcher's `STATES=` line)
    resolve(entries, held, bands)  -> {"open": [{id, rootless, clicks, bands}], "blocked": {id: {reason, detail}}}

stdlib only.
"""
from __future__ import annotations

import json
import re
from typing import Dict, List, Optional, Sequence

from .plan import MAP_BANDS

INITIAL = "initial"
LAYOUT_STATES = {"wide-window": "desktop"}   # a state that is only a window size: the leg that has it
STATE_NOT_HELD = "STATE_NOT_HELD"
BAD_WALK = "BAD_WALK"
NO_DEVICE = "NO_DEVICE"

_KEY = re.compile(r"^(state|from|trigger|none):(?:\s+(.*))?$")
_DOUBLE = re.compile(r'"(?:[^"\\]|\\.)*"')
_SINGLE = re.compile(r"'(?:[^']|'')*'")
_STATE_NAME = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*\Z")


def _scalars(text: str) -> List[str]:
    """Every scalar in `text`: one plain or quoted value, or a `[a, b]` flow list; a trailing ` # comment` is dropped.

    A quoted value is read by its quotes first: a CSS selector holds ` #id`, which is not a comment."""
    text = text.strip()
    if text.startswith("["):
        out, rest = [], text[1:].lstrip()
        while rest and not rest.startswith("]"):
            quoted = _DOUBLE.match(rest) or _SINGLE.match(rest)
            raw = quoted.group(0) if quoted else re.split(r"[,\]]", rest, maxsplit=1)[0]
            out += _scalars(raw)
            rest = rest[len(raw):].lstrip().removeprefix(",").lstrip()
        return out
    double, single = _DOUBLE.match(text), _SINGLE.match(text)
    if double:
        try:
            return [json.loads(double.group(0))]
        except ValueError:
            return [double.group(0)[1:-1]]
    if single:
        return [single.group(0)[1:-1].replace("''", "'")]
    plain = "" if text.startswith("#") else re.sub(r"\s+#.*$", "", text)
    return [plain] if plain else []


def parse_walk(lines: Sequence[str]) -> Dict[str, object]:
    """One entry's `walk` block (the lines under its `walk:` key) as `{state, from, trigger, none}`, absent keys left out."""
    out: Dict[str, object] = {}
    key: Optional[str] = None
    folded, key_indent = False, 0
    parts: Dict[str, List[str]] = {}
    for raw in lines:
        text = raw.strip()
        if not text or (text.startswith("#") and not folded):
            continue
        found = _KEY.match(text)
        if found and not (folded and len(raw) - len(raw.lstrip()) > key_indent):
            key, value = found.group(1), (found.group(2) or "").strip()
            key_indent = len(raw) - len(raw.lstrip())
            folded = bool(re.match(r"[>|][+-]?$", value))
            parts[key] = [] if folded else _scalars(value)
        elif key and folded:
            parts[key].append(text)
        elif key and text.startswith("- "):
            parts[key] += _scalars(text[2:])
    for name, values in parts.items():
        if values:
            out[name] = values if name == "trigger" else " ".join(values)
    return out


def parse_states(line: str) -> List[str]:
    """The state names of a launcher's `STATES=a,b` line; anything that is not a name is dropped."""
    names = (n.strip() for n in line.partition("=")[2].split(","))
    return [n for n in names if _STATE_NAME.match(n)]


def _chain(entry: dict, by_id: Dict[str, dict]) -> "tuple[List[dict], Optional[str]]":
    """The entry's openings from the outermost surface in, and what is wrong with them (None when nothing is)."""
    chain, seen = [entry], {entry["id"]}
    while "from" in chain[0]["walk"]:
        parent_id = str(chain[0]["walk"]["from"])
        parent = by_id.get(parent_id)
        if parent is None or parent_id in seen:
            return chain, f"`from: {parent_id}` " + ("leads back to itself" if parent else "is not in the map")
        if not parent.get("walk") or "none" in parent["walk"]:
            return chain, f"`from: {parent_id}` is not walkable itself"
        seen.add(parent_id)
        chain.insert(0, parent)
    return chain, None


def resolve(entries: Sequence[dict], held: Sequence[str], bands: Sequence[str]) -> Dict[str, object]:
    """What the walk opens and what it cannot, for every entry that declares a trigger or a state.

    `open` is ordered shallowest first, so a surface is measured by its own opening before a deeper one shows it in
    passing. `bands` are the ones this run has a device for; an entry is tried on the phone first and on the desktop
    only when the phone does not show it, unless its state is a window size. A root-less entry with no trigger of its
    own has nothing to click and nothing to look for: its parent covers it, so it is in neither list."""
    by_id = {str(e["id"]): e for e in entries}
    opening: List[dict] = []
    blocked: Dict[str, Dict[str, str]] = {}
    for entry in entries:
        walk = entry.get("walk") or {}
        if not walk or "none" in walk or (entry["rootless"] and "trigger" not in walk):
            continue
        chain, fault = _chain(entry, by_id)
        states = [str(c["walk"]["state"]) for c in chain if c["walk"].get("state") not in (None, INITIAL)]
        missing = sorted({s for s in states if s not in LAYOUT_STATES and s not in held})
        layout = {LAYOUT_STATES[s] for s in states if s in LAYOUT_STATES}
        wanted = [b for b in MAP_BANDS if b in bands and (not layout or b in layout)]
        if fault:
            blocked[entry["id"]] = {"reason": BAD_WALK, "detail": fault}
        elif missing:
            blocked[entry["id"]] = {"reason": STATE_NOT_HELD, "detail": ", ".join(missing)}
        elif not wanted:
            blocked[entry["id"]] = {"reason": NO_DEVICE, "detail": ", ".join(sorted(layout)) or "no device"}
        else:
            opening.append({"id": entry["id"], "rootless": entry["rootless"], "bands": wanted,
                            "clicks": [str(t) for c in chain for t in c["walk"].get("trigger", [])]})
    opening.sort(key=lambda e: len(e["clicks"]))
    return {"open": opening, "blocked": blocked}
