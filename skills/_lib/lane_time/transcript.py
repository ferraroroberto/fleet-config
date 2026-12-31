"""Read one Claude Code session transcript as a lane: its tool calls, background runs and gates.

Each tool call is classified by its command. A transcript that is not an issue lane, or has no event
in the window, is not a lane.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from lane_time.split import split_time

_HEREDOC = re.compile(r"<<-?\s*'?\"?(\w+)'?\"?.*?\n\1\b", re.S)
_WAIT = re.compile(r"wait_for_sentinel|\bsleep\b|Start-Sleep|\buntil\b|\bwhile\b|Wait-Process|tail -f", re.I)
_BACKGROUND_ID = re.compile(r"(?:background with ID: |moved to the background[^:]*ID: |with ID: )(\w+)")
_LANE_HEAD = re.compile(r"issue-(start|yolo)|issue-add now|issue-finish")
_LANE_PROMPT = re.compile(r"issue-(start|yolo|finish|add)")
_HINTS = (("mac", r"mac[_.-]?(pre|log|check)|mac\.log"), ("e2e", r"e2e"), ("gate", r"gate|evidence="),
          ("baseline", r"refresh|baseline"), ("tests", r"pytest|tests?\b"))
UNATTRIBUTED = "wait?"
HEAD_CHARS = 120_000
# A lane loads its skill and project instructions, so a smaller transcript is not one.
MIN_BYTES = 300_000
# A lane ends a little after its merge; later turns in the same session are not lane time.
AFTER_MERGE_S = 600


def parse_ts(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def classify(command: str) -> Optional[str]:
    """The activity a shell command is, or None for ordinary tool work."""
    c = _HEREDOC.sub(" ", command)
    if "mac_premerge" in c and not re.search(r"\b(cat|grep|sed|head)\b[^;|&]*mac_premerge", c):
        return "mac"
    if re.search(r"gh pr checks|gh run (watch|view|list)", c):
        return "ci"
    if re.search(r"gate_evidence\.py\S*\s+run\b", c):
        return "tests" if re.search(r"--label\s+red", c) else "gate"
    if re.search(r"(powershell|pwsh|&|-File)[^;|\n]*verify-before-ship"
                 r"|python\S*\"?\s+\S*tests/run_acceptance\.py(?!\s+--help)", c, re.I):
        return "gate"
    if re.search(r"clone_baseline\.py\S*\s+refresh", c):
        return "baseline"
    if re.search(r"run-e2e|pytest[^;|\n]*tests[/\\]e2e", c) and "--ignore=tests/e2e" not in c:
        return "e2e"
    if re.search(r"-m pytest|\bpytest\b|python\S*\s+\S*tests[/\\]\S+\.py|-m unittest|npx vitest|npm test"
                 r"|FLEET_\w*ONLY", c):
        return "tests"
    return None


def hint(text: str) -> str:
    """What a wait or background run is waiting for, as far as its own words say."""
    low = text.lower()
    return next((name for name, pattern in _HINTS if re.search(pattern, low)), UNATTRIBUTED)


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return " ".join(x.get("text", "") for x in content or [] if isinstance(x, dict))


class _Lane:
    """What one transcript has shown so far."""

    def __init__(self) -> None:
        self.events: List[Tuple[float, str]] = []
        self.calls: List[Tuple[float, float, str]] = []
        self.background: Dict[str, List[Any]] = {}
        self.gates: List[Tuple[float, float, Optional[str]]] = []
        self.marks: List[Tuple[float, str]] = []
        self.merges: List[float] = []
        self.guard_waits: List[int] = []
        self.pending: Dict[str, Tuple[float, str, Dict[str, Any]]] = {}
        self.prompt: Optional[str] = None
        self.bad_lines = 0

    def add(self, line: str, until: float) -> None:
        try:
            row = json.loads(line)
        except ValueError:
            self.bad_lines += 1
            return
        stamp = row.get("timestamp")
        if not stamp or row.get("isSidechain"):
            return
        t = parse_ts(stamp)
        if t > until:
            return
        kind = row.get("type")
        message = row.get("message") or {}
        content = message.get("content") if isinstance(message, dict) else None
        if kind == "queue-operation" or (kind == "user" and isinstance(content, str)):
            self._incoming(t, kind, str(row.get("content") or content))
            return
        if kind not in ("user", "assistant"):
            return
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                self.pending[block["id"]] = (t, block["name"], block.get("input") or {})
            elif isinstance(block, dict) and block.get("type") == "tool_result":
                self._result(t, block)
        ended = kind == "assistant" and message.get("stop_reason") == "end_turn"
        self.events.append((t, "end" if ended else kind[0]))

    def _incoming(self, t: float, kind: str, text: str) -> None:
        for task_id in re.findall(r"<task-id>(\w+)</task-id>", text):
            run = self.background.get(task_id)
            if run and run[1] is None:
                run[1] = t
        if kind == "user" and self.prompt is None and not text.startswith("<local"):
            self.prompt = text
        self.events.append((t, "in"))

    def _result(self, t: float, block: Dict[str, Any]) -> None:
        use = self.pending.pop(block.get("tool_use_id"), None)
        if not use:
            return
        started, name, args = use
        output = _result_text(block.get("content"))
        command = str(args.get("command") or "")
        shell = name in ("Bash", "PowerShell")
        activity = classify(command) if shell else None
        moved = _BACKGROUND_ID.search(output)
        if moved:
            behind = activity
            if behind is None and shell and re.search("gate|pytest|e2e", command):
                behind = hint(command + str(args.get("description")))
            self.background.setdefault(moved.group(1), [started, None, behind])
        if name in ("Agent", "Task"):
            activity = "agent"
        elif activity is None and (shell or name == "Monitor") and _WAIT.search(command):
            activity = "W:" + hint(command + " " + str(args.get("description") or ""))
        self.calls.append((started, t, activity or "tool"))
        if activity == "gate":
            self.gates.append((started, t, moved.group(1) if moved else None))
        self._side_effects(t, name, command)
        self.guard_waits += [int(w) for w in re.findall(r"PORT_GUARD=(?:ok|unknown|timeout) waited=(\d+)s", output)]

    def _side_effects(self, t: float, name: str, command: str) -> None:
        if name in ("Edit", "Write") or re.search(
                r"sed -i|git apply|git commit|write_text|\.write\(|open\([^)]*'w'|cat >", command):
            self.marks.append((t, "edit"))
        if re.search(r"git (merge|rebase|pull)[^;\n]*(origin|main)", command):
            self.marks.append((t, "main"))
        if "gh pr merge" in _HEREDOC.sub("", command):
            self.merges.append(t)

    def gate_runs(self) -> List[Tuple[float, Optional[float]]]:
        """(start, seconds) per gate; seconds is None when a background gate never reported its end."""
        runs = []
        for start, end, task_id in self.gates:
            if task_id and task_id in self.background:
                end = self.background[task_id][1]
            runs.append((start, None if end is None else end - start))
        return sorted(runs, key=lambda r: r[0])

    def rerun_reasons(self) -> List[str]:
        """Why each gate after the first ran: an edit, a main merge, or the same tree again."""
        starts = [start for start, _ in self.gate_runs()]
        reasons = []
        for first, second in zip(starts, starts[1:]):
            seen = {what for t, what in self.marks if first < t < second}
            reasons.append("edit" if "edit" in seen else "main" if "main" in seen else "same")
        return reasons


def read_lane(path: str, since: float, until: float) -> Optional[Dict[str, Any]]:
    """The lane in one transcript, `{"error": ...}` when it cannot be read, or None when it is not one."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            if not _LANE_HEAD.search(handle.read(HEAD_CHARS)):
                return None
            handle.seek(0)
            lane = _Lane()
            for line in handle:
                lane.add(line, until)
    except OSError as exc:
        # security-exempt: a local report on this machine's own transcripts
        return {"error": str(exc)}
    if not lane.events or not lane.prompt or not _LANE_PROMPT.search(lane.prompt):
        return None
    lane.events.sort()
    first, last = lane.events[0][0], lane.events[-1][0]
    if last < since:
        return None
    if lane.merges:
        last = min(last, max(lane.merges) + AFTER_MERGE_S)
    runs = [(a, last if b is None else b, c) for a, b, c in lane.background.values() if c]
    issue = re.search(r"issue-\w+ (?:now )?#?(\d+)", lane.prompt)
    return {
        "session": os.path.splitext(os.path.basename(path))[0],
        "issue": int(issue.group(1)) if issue else None,
        "start": first,
        "total": last - first,
        "out": split_time(first, last, lane.events, lane.calls, runs),
        "gates": [seconds for _, seconds in lane.gate_runs()],
        "why": lane.rerun_reasons(),
        "merged": bool(lane.merges),
        "guard": lane.guard_waits,
        "unfinished_runs": sum(1 for _, end, c in lane.background.values() if c and end is None),
        "bad_lines": lane.bad_lines,
    }
