"""Stage 3c of /design-review — what the walk opened against the app's `data-surface` ids and its surface map.

Pure: reads a `metrics.json` document, returns one JSON-able record. The scaffold's UX surface ratchet checks ids
statically, so a dialog, drill-in or state built with no id at all is invisible to it; the walk and the e2e capture
open surfaces for real, which makes them the cross-check (project-scaffolding `docs/ux-surface-map.md`; the map is the app's `docs/ux-surfaces.yaml`).

Coverage findings, never part of the grade:

  * `no_id`       surfaces the run opened that carry no `data-surface`, or an id other than the one the test named
                  (`surface(page, "<name>")` takes the same name form as an id). An e2e capture is compared by its
                  name; any other screen contributes each open overlay root whose own or nearest ancestor carries
                  no id.
  * `never_walked` map entries with an element root whose id no screen showed and no capture named, each with why when
                  the map walk knows: the state it needs is not held by the synthetic instance, or no device for it.
  * `failed`      entries the map walk (`map_walk.py`) tried to open by their own `walk`, that did not open and that
                  nothing else opened. A dialog the walk only forced open with `showModal()` does not count as opened.

`not_walkable` lists the entries declared `walk: none: <reason>` with their reason. It is a statement, not a finding:
such an entry is in no other list, and is never counted as walked.

A root-less map entry (`root:` with `none: <reason>`) is exempt from `no_id` and `never_walked`: it has no element to
carry an id. It is in `failed` when a click it declares did not land.
`status` is `unknown` when no measured screen carries the listing (metrics captured before it existed), and
`never_walked` is `None` when the app has no map, so a missing input never reads as "nothing missed".

Public surface:

    read_map(root)             -> {"file", "entries": [{id, rootless, walk?}], "error"}; `file` None = no map
    opened_ids(doc)            -> {id}         (ids a screen reached by clicking showed)
    report(doc)                -> {"status", "no_id", "never_walked", "why_not", "failed", "not_walkable", "walked", "map"}
    report_items(rep)          -> [str]        (the report's method lines)
    summaries(rep)             -> [dict]       (filing summaries: SURF-01, SURF-02, SURF-03)
    carry_statuses(body, rep)  -> {id: status} (for lines already on the issue body)

stdlib only.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

from . import measure, plan, surface_walk

ID_RE = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*\Z")
DEFAULT_MAP = "docs/ux-surfaces.yaml"
SAMPLE = 8            # ids named per line in the report and the issue; the counts stay true
SEVERITY = "P2"
CODES = ("SURF-01", "SURF-02", "SURF-03")
STANDARD = "project-scaffolding docs/ux-surface-map.md (Code carries the id)"  # the convention page keeps this name

_ITEM_ID = re.compile(r"^(?P<indent>\s*)-\s+id:\s*(?P<id>.*)$")
_ITEM_START = re.compile(r"^\s*-\s")
_KEY = re.compile(r"^(?P<key>[A-Za-z_][\w-]*):(?:\s+(?P<value>.*))?$")


def _value(text: Optional[str]) -> str:
    """A scalar's text: the trailing ` # comment` and one pair of quotes dropped (an id never holds either)."""
    text = re.sub(r"\s+#.*$", "", (text or "").strip())
    return text[1:-1] if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"" else text


def parse_map(text: str) -> List[Dict[str, object]]:
    """`[{id, rootless, walk}]` for every `surfaces` item of a `docs/ux-surfaces.yaml`.

    Reads only what the comparison needs: each item's `id` (its first key, as the scaffold's template writes it),
    whether its `root` is `none: <reason>` (rootless) rather than `data-surface`, and its `walk` when it declares one. The scaffold ratchet validates the
    full schema, so an entry with an invalid id is skipped here, but a `surfaces` item that does not open with `id:`
    raises `ValueError` naming the line rather than reading it as nothing."""
    lines = text.splitlines()
    entries: List[Dict[str, object]] = []
    in_surfaces = False
    item: Optional[tuple] = None   # (id, key_indent, root_state) while inside an item
    walk: List[str] = []           # the lines under the item's `walk:` key
    in_walk = False

    def close() -> None:
        if item is not None and ID_RE.match(item[0]):
            declared = surface_walk.parse_walk(walk)
            entries.append({"id": item[0], "rootless": item[2] == "none", **({"walk": declared} if declared else {})})

    for number, raw in enumerate(lines, 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent == 0 and not (in_surfaces and _ITEM_START.match(raw)):   # YAML allows `surfaces:` items unindented
            close()
            item = None
            in_surfaces = raw.split("#")[0].strip() == "surfaces:"
            continue
        if not in_surfaces:
            continue
        found = _ITEM_ID.match(raw)
        if found and (item is None or indent <= item[1] - 2):
            close()
            item, walk, in_walk = (_value(found.group("id")), indent + 2, ""), [], False
            continue
        if _ITEM_START.match(raw) and (item is None or indent <= item[1] - 2):
            raise ValueError(f"line {number}: a surfaces item must open with `id:`")
        if item is None or indent < item[1]:
            continue
        key = _KEY.match(raw.strip())
        if indent == item[1]:
            in_walk = bool(key and key.group("key") == "walk")
        elif in_walk:
            walk.append(raw)
        if indent == item[1] and key and key.group("key") == "root":
            item = (item[0], item[1], "element" if _value(key.group("value")) else "pending")
        elif item[2] == "pending" and indent > item[1] and key and key.group("key") == "none":
            item = (item[0], item[1], "none" if _value(key.group("value")) else "element")
    close()
    return entries


def read_map(root: Optional[Path], rel: Optional[str] = None) -> Dict[str, object]:
    """The target's surface map as `{file, entries, error}`; `file` is None when it has none (not adopted: no refusal).

    A map still in Markdown is read as unreadable with a note to convert it: never-walked entries are then unknown."""
    path = Path(root or ".") / (rel or DEFAULT_MAP)
    if not root or not path.is_file():
        return {"file": None, "entries": [], "error": None}
    name = rel or DEFAULT_MAP
    if path.suffix.lower() not in (".yaml", ".yml"):
        return {"file": name, "entries": [], "error": f"{path.name} is a Markdown map: convert it to docs/ux-surfaces.yaml"}
    try:
        return {"file": name, "entries": parse_map(path.read_text(encoding="utf-8")), "error": None}
    except (OSError, ValueError) as exc:
        # security-exempt: a local report naming why the repo's own map did not parse
        return {"file": name, "entries": [], "error": f"{path.name}: {exc}"}


def _listed(s: dict) -> Optional[dict]:
    """A measured screen's `coverage` listing, or None when the screen carries none (never read as empty)."""
    if s.get("status") != "ok" or not isinstance(s.get("metrics"), dict):
        return None
    ids = measure.metric_value(s["metrics"], "coverage.surface_ids")
    roots = measure.metric_value(s["metrics"], "coverage.open_roots")
    if not isinstance(ids, list) or not isinstance(roots, list):
        return None
    return {"ids": {str(i) for i in ids}, "roots": [r for r in roots if isinstance(r, dict)]}


def _capture_miss(name: str, listing: dict) -> Optional[Dict[str, object]]:
    """The `no_id` record for an e2e capture whose page shows no `data-surface` equal to `name`, else None."""
    if name in listing["ids"]:
        return None
    roots = listing["roots"]
    root = roots[-1] if roots else {}   # the last open root in document order is the one the test just opened
    others = [r.get("id") for r in roots if r.get("id")]
    return {"surface": name, "root": root.get("key"), "found": (others[-1] if others else None)}


def opened_ids(doc: dict) -> set:
    """Every id a screen showed, or a capture named, without counting a dialog the walk only forced open."""
    out: set = set()
    for s in doc.get("screens") or []:
        if not isinstance(s, dict) or s.get("kind") == "dialog":
            continue
        if s.get("source") == "e2e" and s.get("surface"):
            out.add(str(s["surface"]))
        out |= (_listed(s) or {"ids": set()})["ids"]
    return out


def _map_walk_split(doc: dict, entries: List[dict], walked: set) -> Dict[str, object]:
    """The map's entries nothing opened, by what is known: `never_walked` (with `why_not`), `failed`, `not_walkable`."""
    results = (doc.get("map_walk") or {}).get("results") or {}
    opened = opened_ids(doc)
    out: Dict[str, object] = {"never_walked": [], "why_not": {}, "failed": [], "not_walkable": [], "unmeasured": []}
    for e in sorted(entries, key=lambda e: str(e["id"])):
        sid, walk, result = str(e["id"]), e.get("walk") or {}, results.get(e["id"]) or {}
        why = {"id": sid, "reason": result.get("reason"), "detail": result.get("detail")}
        if "none" in walk:
            out["not_walkable"].append({"id": sid, "reason": walk["none"]})  # type: ignore[attr-defined]
        elif sid in opened:
            continue
        elif result.get("status") == plan.MAP_OPENED:
            if result.get("reason"):
                out["unmeasured"].append(sid)  # type: ignore[attr-defined]
        elif result.get("status") == plan.MAP_FAILED or result.get("reason") == surface_walk.BAD_WALK:
            out["failed"].append(why)  # type: ignore[attr-defined]
        elif result.get("status") == plan.MAP_BLOCKED and not e["rootless"]:
            out["never_walked"].append(sid)  # type: ignore[attr-defined]
            out["why_not"][sid] = f"{result['reason']}: {result['detail']}"  # type: ignore[index]
        elif not e["rootless"] and sid not in walked:
            out["never_walked"].append(sid)  # type: ignore[attr-defined]
    return out


def report(doc: dict) -> Dict[str, object]:
    """The record for one metrics document (see the module docstring)."""
    no_id: Dict[str, Dict[str, object]] = {}
    walked: set = set()
    listed = False
    entries_by_id = {e["id"]: e for e in ((doc.get("surface_map") or {}).get("entries") or [])}
    for s in doc.get("screens") or []:
        if not isinstance(s, dict):
            continue
        listing = _listed(s)
        if listing is None:
            if s.get("source") == "e2e" and s.get("surface"):
                walked.add(str(s["surface"]))   # a capture that could not be listed still names a surface it opened
            continue
        listed = True
        walked |= listing["ids"]
        name = str(s["surface"]) if s.get("source") == "e2e" and s.get("surface") else None
        if name:
            walked.add(name)
            entry = entries_by_id.get(name)
            miss = _capture_miss(name, listing)
            if miss and not (entry and entry["rootless"]):
                no_id.setdefault(f"surface:{name}", miss)
            continue
        for root in listing["roots"]:
            if not root.get("id") and root.get("key"):
                no_id.setdefault(f"root:{root['key']}", {"surface": None, "root": root["key"], "found": None})
    smap = doc.get("surface_map") if isinstance(doc.get("surface_map"), dict) else None
    split: Dict[str, object] = {"never_walked": None, "why_not": {}, "failed": [], "not_walkable": [], "unmeasured": []}
    if listed and smap and smap.get("file") and not smap.get("error"):
        split = _map_walk_split(doc, smap["entries"], walked)
        walked -= {str(e["id"]) for e in split["not_walkable"]}  # type: ignore[attr-defined]
    # Without the e2e suite's captures an entry whose state only a test sets up looks unopened: listed, never filed.
    partial = isinstance(doc.get("map_walk"), dict) and "e2e" not in doc
    return {"status": "measured" if listed else "unknown",
            "map": ({"file": smap.get("file"), "entries": len(smap.get("entries") or []), "error": smap.get("error")}
                    if smap else None),
            "no_id": sorted(no_id.values(), key=lambda r: (str(r["surface"] or ""), str(r["root"] or ""))),
            **split, "partial": partial, "map_walked": isinstance(doc.get("map_walk"), dict), "map_walk_error": (doc.get("map_walk") or {}).get("error"),
            "walked": len(walked)}


def _name(r: dict) -> str:
    if r.get("surface"):
        return str(r["surface"]) + (f" (page shows `{r['found']}`)" if r.get("found") else "")
    return f"{r.get('root')} (open overlay)"


def _sample(items: List[str]) -> str:
    more = f" +{len(items) - SAMPLE} more" if len(items) > SAMPLE else ""
    return ", ".join(items[:SAMPLE]) + more


def report_items(rep: Optional[dict]) -> List[str]:
    """The report's method lines: what the surface-id comparison found, or why it could not."""
    if not isinstance(rep, dict) or rep.get("status") != "measured":
        return []   # a run with no `surface_map` key or no listing says nothing here: a plain walk is unchanged
    items: List[str] = []
    no_id = rep.get("no_id") or []
    if no_id:
        items.append(f"opened with no id: {len(no_id)} surface{'s' if len(no_id) != 1 else ''} the run opened carry no "
                     f"matching `data-surface` ({_sample([_name(r) for r in no_id])}); give the surface's root the id "
                     "its map entry and its `surface(page, name)` call use. Coverage only: the grade does not count it")
    smap = rep.get("map")
    if smap and smap.get("error"):
        items.append(f"surface map unreadable ({smap['error']}): never-walked entries are unknown, not none")
    elif not smap:
        pass    # a run without `--e2e` read no map, so it compared none
    elif rep.get("never_walked") is None:
        items.append("no surface map in this repo (docs/ux-surfaces.yaml): map entries the walk never opened are unknown")
    elif rep["never_walked"]:
        n = _with_why(rep)
        items.append(f"never walked: {len(n)} map entr{'ies' if len(n) != 1 else 'y'} with an element root no screen showed "
                     f"and no capture named ({_sample(n)}); call surface(page, id) in the e2e test that opens each one. "
                     "Coverage only: the grade does not count it")
    if rep.get("map_walk_error"):
        items.append(f"the map walk did not finish ({rep['map_walk_error']}): the entries it never reached were not attempted")
    failed = rep.get("failed") or []
    if failed:
        items.append(f"declared walkable but did not open: {len(failed)} ({_failures(failed)}); fix the entry's `walk` in the "
                     "map, or the surface. Coverage only: the grade does not count it")
    if rep.get("unmeasured"):
        items.append(f"opened but closed by themselves before they could be measured: {', '.join(rep['unmeasured'])}; no rule judged them")
    out_of_reach = rep.get("not_walkable") or []
    if out_of_reach:
        items.append(f"not walkable by declaration: {len(out_of_reach)} ("
                     + "; ".join(f"{e['id']}: {e['reason']}" for e in out_of_reach) + ")")
    return items


def _with_why(rep: dict) -> List[str]:
    why = rep.get("why_not") or {}
    return [f"{i} ({why[i]})" if i in why else i for i in rep.get("never_walked") or []]


def _failures(failed: List[dict]) -> str:
    """Every failed entry with its reason: the ids are the finding, so the list is never cut."""
    return "; ".join(f"{f['id']}: {f['reason']}" + (f" ({f['detail']})" if f.get("detail") else "") for f in failed)


def summaries(rep: Optional[dict]) -> List[dict]:
    """Filing summaries for the app's managed issue; a list that is empty files nothing."""
    if not isinstance(rep, dict) or rep.get("status") != "measured":
        return []
    out = []
    no_id = rep.get("no_id") or []
    if no_id:
        out.append({"id": CODES[0], "severity": SEVERITY, "owner": "app", "standard": STANDARD, "apps": [],
                    "title": "surfaces opened by the run carry no matching data-surface id",
                    "detail": f"{len(no_id)}: {_sample([_name(r) for r in no_id])}"})
    never = [] if rep.get("partial") else _with_why(rep)
    if never:
        out.append({"id": CODES[1], "severity": SEVERITY, "owner": "app", "standard": STANDARD, "apps": [],
                    "title": "surface-map entries the walk never opened",
                    "detail": f"{len(never)}: {_sample(never)}"})
    failed = rep.get("failed") or []
    if failed:
        out.append({"id": CODES[2], "severity": SEVERITY, "owner": "app", "standard": STANDARD, "apps": [],
                    "title": "surface-map entries declared walkable that did not open",
                    "detail": f"{len(failed)}: {'; '.join(f['id'] + ' (' + str(f['reason']) + ')' for f in failed)}"})
    return out


def _can_clear(code: str, rep: dict) -> bool:
    if rep.get("never_walked") is None:
        return False
    return not rep.get("partial") if code == CODES[1] else rep.get("map_walked") is True and not rep.get("map_walk_error")


def carry_statuses(body_lines: List[str], rep: Optional[dict]) -> Dict[str, str]:
    """Statuses for the `SURF-*` lines already on the body that this run does not list again.

    `pass` = the comparison ran and the list is now empty (fixed); `unmeasured` = it could not run (carried)."""
    out: Dict[str, str] = {}
    measured = isinstance(rep, dict) and rep.get("status") == "measured"
    now = {s["id"] for s in summaries(rep)}
    for code in CODES:
        if code in now:
            continue
        if code != CODES[0] and measured and not _can_clear(code, rep):
            out[code] = "unmeasured"       # this run could not compare, so the old list is neither confirmed nor cleared
        else:
            out[code] = "pass" if measured else "unmeasured"
    return {c: v for c, v in out.items() if any(f"**{c}**" in l for l in body_lines)}
