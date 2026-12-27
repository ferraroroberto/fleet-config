"""Write the report's numbers as markdown. The public form carries no path, hostname or session id."""

from __future__ import annotations

import re
import socket
from typing import Any, Dict, List, Optional

from lane_time.summary import CATEGORIES

UNKNOWN = "unknown"
_LABELS = {
    "gate": "Local gate, including its queue", "e2e": "e2e run outside the gate",
    "tests": "Targeted tests while building", "baseline": "Baseline refresh", "mac": "Mac pre-merge check",
    "ci": "Waiting on CI", "wait?": "Waits with unknown cause", "agent": "Sub-agents",
    "tool": "Other tool calls", "model": "Model", "idle": "Idle (left out of the shares)",
}


def _pct(value: Optional[float]) -> str:
    return UNKNOWN if value is None else f"{value * 100:.1f}%"


def _min(seconds: Optional[float]) -> str:
    return UNKNOWN if seconds is None else f"{seconds / 60:.0f}"


def _sec(seconds: Optional[float]) -> str:
    return UNKNOWN if seconds is None else f"{seconds:.0f} s"


def _num(value: Optional[float]) -> str:
    return UNKNOWN if value is None else f"{value:g}"


def _pair(spread: Dict[str, Optional[float]], fmt: Any) -> str:
    return f"{fmt(spread['median'])} / {fmt(spread['p90'])}"


def _table(header: List[str], rows: List[List[str]]) -> List[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows] + [""]


def _time_split(data: Dict[str, Any]) -> List[str]:
    whole = data["all"]
    out = [f"{whole['lanes']} lanes ({whole['merged']} merged), {whole['active_hours']:.0f} active hours.",
           f"Verification share of active time: {_pct(whole['verify_share_pooled'])} "
           f"(median lane {_pct(whole['verify_share']['median'])}).",
           f"Lane minutes, median / p90: {_pair(whole['lane_seconds'], _min)} "
           f"(active {_pair(whole['active_seconds'], _min)}).", "", "## Time split", ""]
    out += _table(["Activity", "Hours", "Share of active time"],
                  [[_LABELS[k], f"{whole['categories'][k]['hours']:.1f}", _pct(whole['categories'][k]['share'])]
                   for k in CATEGORIES])
    out += ["## Per repo (median / p90)", ""]
    rows = []
    for repo, g in data["per_repo"].items():
        rows.append([repo, str(g["lanes"]), _pair(g["lane_seconds"], _min),
                     _pair(g["gate_seconds_per_lane"], _min), _pair(g["gate_share"], _pct),
                     _pair(g["verify_share"], _pct)])
    return out + _table(["Repo", "Lanes", "Lane minutes", "Gate minutes per lane", "Gate share",
                         "Verification share"], rows)


def _gates(data: Dict[str, Any]) -> List[str]:
    outcomes = data["gate_outcomes"]
    rows = []
    for repo, g in [("all", data["all"])] + list(data["per_repo"].items()):
        rate = outcomes and (outcomes["all"] if repo == "all" else outcomes["repos"][repo])
        why = g["rerun_why"]
        rows.append([
            repo, _pair(g["gates_per_lane"], _num), _pair(g["gate_run_seconds"], _min),
            ", ".join(f"{k} {why[k]}" for k in sorted(why)) or "none",
            f"{rate['red']} of {rate['runs']} ({_pct(rate['rate'])})" if rate and rate["runs"] else UNKNOWN,
        ])
    out = ["## Gates", ""] + _table(
        ["Repo", "Gates per lane, median / p90", "Minutes per gate, median / p90", "Rerun after",
         "Red recorded runs"], rows)
    note = "Red runs come from the recorded gate outcomes; the `all` row is every repo on record"
    if outcomes is None:
        return out + [note + ", which could not be read.", ""]
    return out + [f"{note}, since {str(outcomes['first'])[:10]}. {outcomes['unattributed']} runs match no "
                  "known checkout, so their repo is unknown and the per-repo counts are partial.", ""]


def _named(rows: List[Dict[str, Any]], public: bool) -> List[List[str]]:
    def name(text: str) -> str:
        return re.split(r"[/\\]", text.split("::")[0])[-1] + text[len(text.split("::")[0]):] if public else text

    return [[name(r["name"]), str(r["n"]), _sec(r["median"]), _sec(r["p90"])] for r in rows]


def _stages(data: Dict[str, Any], public: bool) -> List[str]:
    stages = data["stages"]
    header = ["Stage or test", "Runs", "Median", "p90"]
    out = ["## Slowest stages", ""]
    ledger = stages["ledger"]
    if ledger is None:
        out += [f"Unit ledger (fleet-config): {UNKNOWN}.", ""]
    else:
        out += [f"Unit ledger (fleet-config), {ledger['runs']} gate runs, gate median / p90 "
                f"{_pair(ledger['run_seconds'], _sec)}:", ""] + _table(header, _named(ledger["units"], public))
    for repo in data["repos"]:
        history = stages["histories"].get(repo)
        if not history:
            continue
        out += [f"{repo}, phase history of {history['runs']} gate runs:", ""]
        out += _table(header, _named(history["phases"] + history["tests"], public))
    without = [r for r in data["repos"] if r not in stages["histories"]]
    out += [f"Phase history unknown (no log keeps a run inside the window): "
            f"{', '.join(without) or 'none'}.", ""]
    phase, queue = stages["test_phase"], stages["queue"]
    if phase is None:
        return out + [f"Saved gate logs: {UNKNOWN}.", ""]
    rows = [[repo, str(v["logs"]), _sec(v["median"])] for repo, v in sorted(phase.items())]
    out += ["Longest test phase in saved passing gate logs:", ""] + _table(["Repo", "Logs", "Median"], rows)
    return out + [f"Gate queue: recorded in {queue['recorded']} of {queue['logs']} saved logs, mean "
                  f"{_sec(queue['mean'])}, median / p90 {_pair(queue, _sec)}, {queue['over_60s']} over 60 s.", ""]


def _unknowns(data: Dict[str, Any]) -> List[str]:
    gaps = data["gaps"]
    ci = data["ci"]
    read = {repo: r for repo, r in ci.items() if r is not None}
    unread = [repo for repo in data["repos"] if repo not in read]
    out = ["## CI history", ""]
    out += _table(["Repo", "Runs", "Hours"],
                  [[r, str(read[r]["runs"]), f"{read[r]['hours']:.1f}"] if r in read else [r, UNKNOWN, UNKNOWN]
                   for r in data["repos"]])
    wait = data["all"]["categories"]["wait?"]["hours"]
    out += ["## Not measured", "",
            f"- {wait:.0f} hours of waits could not be tied to a cause.",
            f"- {data['all']['gate_runs_unfinished']} of {data['all']['gate_runs']} gate runs in transcripts "
            "never reported an end: their duration is unknown.",
            f"- {gaps['unfinished_background_runs']} background runs never reported an end; the time split "
            "counts each to the end of its lane.",
            f"- Unreadable transcripts: {gaps['unreadable_transcripts']}; unreadable lines: "
            f"{gaps['bad_transcript_lines']}.",
            f"- {gaps['too_small_transcripts']} transcripts too small to be a lane were not read.",
            "- Lanes of other harnesses and other machines are unknown: only this machine's Claude Code "
            "transcripts are read.",
            "- Queue time is part of gate time; runs that did not record it have an unknown queue."]
    if not gaps["transcripts_readable"]:
        out.append("- The transcript folder could not be read: every lane number is unknown.")
    if unread:
        out.append(f"- CI history unknown for: {', '.join(unread)}.")
    return out


def redact(text: str) -> str:
    """Last pass over the public form: drive and home paths, session ids, this machine's name."""
    text = re.sub(r"(?<![\w])(?:[A-Za-z]:[\\/]|~[\\/]|/(?:c|Users|home)/)[^\s|`]*", "<path>", text)
    text = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<id>", text, flags=re.I)
    host = socket.gethostname()
    return re.sub(re.escape(host), "<host>", text, flags=re.I) if host else text


def render(data: Dict[str, Any], window: str, public: bool) -> str:
    lines = ["# Lane time", "", f"Window: {window}. Repos: {', '.join(data['repos']) or UNKNOWN}.", ""]
    if not data["all"]["lanes"]:
        lines += [f"No lane was found, so every lane number is {UNKNOWN}.", ""]
    else:
        lines += _time_split(data) + _gates(data)
    lines += _stages(data, public) + _unknowns(data)
    text = "\n".join(lines) + "\n"
    return redact(text) if public else text
