"""Turn lanes and records into the report's numbers. A number with no sample is None (unknown)."""

from __future__ import annotations

import statistics
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence

CATEGORIES = ("gate", "e2e", "tests", "baseline", "mac", "ci", "wait?", "agent", "tool", "model", "idle")
VERIFY = ("gate", "e2e", "tests", "baseline", "mac", "ci")
TOP = 10


def median(values: Sequence[float]) -> Optional[float]:
    return statistics.median(values) if values else None


def p90(values: Sequence[float]) -> Optional[float]:
    return sorted(values)[min(len(values) - 1, int(0.9 * len(values)))] if values else None


def _spread(values: Sequence[float]) -> Dict[str, Optional[float]]:
    return {"median": median(values), "p90": p90(values)}


def _ratio(part: float, whole: float) -> Optional[float]:
    return part / whole if whole else None


def group(lanes: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """The breakdown of one set of lanes. Shares are of active (not idle) time."""
    active = [lane["total"] - lane["out"].get("idle", 0) for lane in lanes]
    total_active = sum(active)
    categories = {}
    for name in CATEGORIES:
        values = [lane["out"].get(name, 0) for lane in lanes]
        whole = sum(lane["total"] for lane in lanes) if name == "idle" else total_active
        categories[name] = {"hours": sum(values) / 3600, "share": _ratio(sum(values), whole)}
    shares = {key: [sum(l["out"].get(k, 0) for k in kinds) / a for l, a in zip(lanes, active) if a]
              for key, kinds in (("gate_share", ("gate",)), ("verify_share", VERIFY))}
    gates = [s for lane in lanes for s in lane["gates"]]
    finished = [s for s in gates if s is not None]
    return {
        "lanes": len(lanes),
        "merged": sum(lane["merged"] for lane in lanes),
        "active_hours": total_active / 3600,
        "lane_seconds": _spread([lane["total"] for lane in lanes]),
        "active_seconds": _spread(active),
        "gate_seconds_per_lane": _spread([lane["out"].get("gate", 0) for lane in lanes]),
        "gate_share": _spread(shares["gate_share"]),
        "verify_share": _spread(shares["verify_share"]),
        "verify_share_pooled": _ratio(sum(categories[k]["hours"] for k in VERIFY) * 3600, total_active),
        "categories": categories,
        "gates_per_lane": _spread([len(lane["gates"]) for lane in lanes]),
        "gate_run_seconds": _spread(finished),
        "gate_runs": len(gates),
        "gate_runs_unfinished": len(gates) - len(finished),
        "rerun_why": dict(Counter(w for lane in lanes for w in lane["why"])),
    }


def failure_rates(events: Optional[Dict[str, Any]], repos: Sequence[str]) -> Optional[Dict[str, Any]]:
    if events is None:
        return None

    def rate(runs: List[Dict[str, Any]]) -> Dict[str, Any]:
        red = sum(r["red"] for r in runs)
        return {"runs": len(runs), "red": red, "rate": _ratio(red, len(runs))}

    return {"first": events["first"], "all": rate(events["runs"]),
            "unattributed": sum(r["repo"] is None for r in events["runs"]),
            "repos": {repo: rate([r for r in events["runs"] if r["repo"] == repo]) for repo in repos}}


def slowest(samples: Dict[str, List[float]], top: int = TOP) -> List[Dict[str, Any]]:
    rows = [{"name": name, "n": len(v), "median": median(v), "p90": p90(v)} for name, v in samples.items() if v]
    return sorted(rows, key=lambda r: -r["median"])[:top]


def stages(ledger: Optional[Dict[str, Any]], histories: Dict[str, Optional[Dict[str, Any]]],
           logs: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ledger": None, "histories": {}, "test_phase": None, "queue": None}
    if ledger is not None:
        out["ledger"] = {"runs": len(ledger["runs"]), "run_seconds": _spread(ledger["runs"]),
                         "units": slowest(ledger["units"])}
    for repo, history in histories.items():
        if history and history["runs"]:
            out["histories"][repo] = {"runs": history["runs"], "phases": slowest(history["phases"], 5),
                                      "tests": slowest(history["tests"], 5)}
    if logs is not None:
        out["test_phase"] = {repo: {"logs": len(v), "median": median(v)} for repo, v in logs["longest"].items()}
        waits = logs["waits"]
        out["queue"] = {"logs": logs["logs"], "recorded": len(waits), "over_60s": sum(w > 60 for w in waits),
                        "mean": statistics.mean(waits) if waits else None, **_spread(waits)}
    return out


def summarise(collected: Dict[str, Any], events: Optional[Dict[str, Any]], stage_data: Dict[str, Any],
              ci: Dict[str, Optional[Dict[str, Any]]]) -> Dict[str, Any]:
    lanes = collected["lanes"]
    repos = collected["repos"]
    return {
        "repos": repos,
        "all": group(lanes),
        "per_repo": {r: group([l for l in lanes if l["repo"] == r]) for r in repos},
        "gate_outcomes": failure_rates(events, repos),
        "stages": stage_data,
        "ci": ci,
        "gaps": {
            "transcripts_readable": collected["root_readable"],
            "unreadable_transcripts": collected["unreadable"],
            "too_small_transcripts": collected["too_small"],
            "unfinished_background_runs": sum(l["unfinished_runs"] for l in lanes),
            "bad_transcript_lines": sum(l["bad_lines"] for l in lanes),
        },
    }
