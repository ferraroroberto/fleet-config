"""The live state the plan's rules rest on: issues from GitHub, machines from Tailscale, today's date.

`gather` runs before the plan lock is taken, because a process call never runs under it. An issue or
machine that could not be read is absent from the result, and every reader treats absent as `unknown`,
never as closed or offline. Tests replace `read_issues` and `read_machines`.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import dataclass, field
from typing import (
    Any,
    Collection,
    Dict,
    FrozenSet,
    Iterable,
    List,
    Optional,
    Set,
    Tuple,
)

import gh_issue_fetch
from fleet_core.state_rows import utc_now
from no_window import NO_WINDOW

from . import conditions
from .status import FINAL

logger = logging.getLogger(__name__)

TAILSCALE_TIMEOUT_SECONDS = 5

_TASK = re.compile(r"^\s*[-*]\s+\[[ xX]\]\s+(.*)$", re.MULTILINE)
_TASK_REF = re.compile(r"(?:https://github\.com/[\w.-]+/([\w.-]+)/issues/|(?:[\w.-]+/)?([\w.-]*)#)([1-9]\d*)")


@dataclass(frozen=True)
class Issue:
    """One issue or pull request as GitHub reports it. `children` maps a child ref to whether it is
    closed, None when only its number is known."""

    closed: bool
    completed: bool = False
    labels: FrozenSet[str] = frozenset()
    children: Dict[str, Optional[bool]] = field(default_factory=dict)


@dataclass(frozen=True)
class Facts:
    """`issues` is keyed by lowercased ref. `machines` maps a lowercased name to online, None when unread."""

    issues: Dict[str, Issue]
    machines: Optional[Dict[str, bool]]
    today: str

    def issue(self, ref: str) -> Optional[Issue]:
        return self.issues.get(ref.lower())


def task_children(repo: str, body: str) -> List[str]:
    """The issue each task-list item of `body` names first: a parent issue's checklist."""
    found: List[str] = []
    for item in _TASK.findall(body):
        match = _TASK_REF.search(item)
        if match:
            ref = f"{match.group(1) or match.group(2) or repo}#{match.group(3)}"
            if ref not in found:
                found.append(ref)
    return found


def _parse(ref: str, node: Dict[str, Any]) -> Issue:
    repo = ref.partition("#")[0]
    state = str(node.get("state") or "").upper()
    children: Dict[str, Optional[bool]] = {child: None for child in task_children(repo, node.get("body") or "")}
    for sub in (node.get("subIssues") or {}).get("nodes") or []:
        name = f"{(sub.get('repository') or {}).get('name') or repo}#{sub['number']}"
        children[name] = str(sub.get("state") or "").upper() == "CLOSED"
    # A merged pull request is finished work; one closed unmerged is not. GitHub leaves an old
    # issue's reason empty, which its own page shows as completed.
    completed = state == "MERGED" or (node.get("__typename") != "PullRequest"
                                      and (node.get("stateReason") or "COMPLETED") == "COMPLETED")
    return Issue(closed=state in ("CLOSED", "MERGED"), completed=completed, children=children,
                 labels=frozenset(str(label.get("name")).lower()
                                  for label in (node.get("labels") or {}).get("nodes") or []))


def read_issues(refs: Collection[str], parents: Collection[str]) -> Dict[str, Issue]:
    """Each readable ref's `Issue`, lowercased; `parents` are the ones whose children are wanted."""
    nodes = gh_issue_fetch.fetch_states(sorted(refs), set(parents))
    return {ref.lower(): _parse(ref, node) for ref, node in nodes.items()}


def read_machines() -> Optional[Dict[str, bool]]:
    """`{lowercased machine name: online}` from `tailscale status`; None when it could not be read."""
    try:
        proc = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TAILSCALE_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
                              creationflags=NO_WINDOW)
        doc = json.loads(proc.stdout)
        nodes = [doc["Self"], *(doc.get("Peer") or {}).values()]
        found: Dict[str, bool] = {}
        for node in nodes:
            # The tailnet name is unique where the host name may not be, and it is what a person types.
            for name in (str(node.get("DNSName") or "").split(".")[0], str(node.get("HostName") or "")):
                if name:
                    found.setdefault(name.lower(), node.get("Online") is True)
        return found
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning("⚠️ chief plan: tailscale state unread (%s)", exc)
        return None


def row_ref(row: Dict[str, Any]) -> str:
    return f"{row['repo']}{row['ref']}"


def after_refs(row: Dict[str, Any]) -> List[str]:
    return [token for token in str(row.get("after") or "").split() if conditions.is_ref(token)]


def _wanted(rows: Iterable[Dict[str, Any]]) -> Tuple[Set[str], Set[str], bool]:
    """`(refs, parents, machines)` the live rows depend on."""
    refs: Set[str] = set()
    parents: Set[str] = set()
    machines = False
    for row in rows:
        if row["status"] in FINAL:
            continue
        gates = [row.get("blocked_by"), row.get("clears")]
        refs.add(row_ref(row))
        refs.update(after_refs(row))
        refs.update(gate for gate in gates if gate and conditions.is_ref(gate))
        machines = machines or any(str(gate or "").startswith(conditions.MACHINE) for gate in gates)
        if row.get("kind") == "umbrella":
            parents.add(row_ref(row))
            refs.update(str(row.get("children") or "").split())
    return refs, parents, machines


def gather(doc: Dict[str, Any], also: Collection[str] = (), parents: Collection[str] = (),
           machines: bool = False) -> Facts:
    """Everything the rules need for `doc`, plus the refs a command is about to write. A plan with no
    live row reads nothing."""
    refs, umbrellas, need_machines = _wanted(doc["queue"])
    refs |= {*also, *parents}
    umbrellas |= set(parents)
    issues = read_issues(refs, umbrellas) if refs else {}
    # A checklist names its children without their state: one more read settles them.
    unread = {child for issue in issues.values() for child, closed in issue.children.items()
              if closed is None and child.lower() not in issues}
    if unread:
        issues = {**read_issues(unread, ()), **issues}
    return Facts(issues=issues, machines=read_machines() if need_machines or machines else None,
                 today=utc_now().date().isoformat())
