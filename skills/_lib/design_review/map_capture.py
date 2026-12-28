"""The map walk's parent side: plan it, run it on the synthetic instance that is already up, collect what it saved.

`capture.py` calls this between the ordinary walk and the instance's stop. `surface_walk.py` decides the openings and
`map_walk.py` performs them in the target's interpreter.

stdlib only.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Dict, List

from fleet_core import runtime_files

from . import plan, surface_ids, surface_walk

MAP_BASE_TIMEOUT_S = 120.0    # the map walk's browser starts
MAP_ENTRY_TIMEOUT_S = 40.0    # per entry: a load, a few clicks and two captures, with room for the ones tried on both legs


def walk_surface_map(doc: Dict[str, object], run_dir: Path, devices: List[str], held: List[str],
                     spawn: Callable[[Path, float], Dict[str, object]]) -> Dict[str, object]:
    """Open each map entry by its own `walk` on the running synthetic instance; its screens join `doc["screens"]`.

    `spawn(plan_path, timeout)` runs the walk child on that instance and returns what `capture.spawn_walk` does.

    Returns `{states, results: {id: {status, reason, detail}}, planned, returncode, timed_out, error}`. An entry the
    ordinary walk already measured (by clicking to it, not by forcing a dialog open) is not opened again. One the plan
    cannot open is `blocked` with its reason. An entry planned and absent from `results` was not attempted."""
    entries = (doc["surface_map"] or {}).get("entries") or []  # type: ignore[attr-defined]
    seen = surface_ids.opened_ids(doc)
    legs = plan.map_legs(devices)
    resolved = surface_walk.resolve(entries, held, list(legs))
    results: Dict[str, dict] = {i: {"status": plan.MAP_BLOCKED, **why} for i, why in resolved["blocked"].items()}  # type: ignore[attr-defined]
    todo = [e for e in resolved["open"] if e["rootless"] or e["id"] not in seen]  # type: ignore[attr-defined]
    rec: Dict[str, object] = {"states": held, "results": results, "planned": len(todo), "returncode": None,
                              "timed_out": False, "error": None}
    if not todo:
        return rec
    plan_path = run_dir / "map_plan.json"
    runtime_files.save_text(plan_path, json.dumps({"legs": legs, "open": todo}, indent=1), encoding="utf-8")
    walk = spawn(plan_path, MAP_BASE_TIMEOUT_S + MAP_ENTRY_TIMEOUT_S * len(todo))
    rec["returncode"], rec["timed_out"] = walk["returncode"], walk["timed_out"]
    for path in sorted((run_dir / "map").glob("*.json")):
        done = json.loads(path.read_text(encoding="utf-8"))
        results[str(done["id"])] = done["result"]
        doc["screens"].extend(done["screens"])  # type: ignore[attr-defined]
    if walk["timed_out"] or walk["returncode"] != 0:
        rec["error"] = "ran out of time" if walk["timed_out"] else f"exit {walk['returncode']}: {str(walk['stderr_tail'])[-300:]}"
    return rec
