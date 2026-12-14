"""`ui_proof judge`: a fresh model reads the PR's proof page before merge, and the gate reads its record.

The launcher's proof judge (app-launcher `src/board/proof_judge.py`) answers
`POST /api/board/proof/{repo}/{pr}/judge` with `ok`, `doubt` (its doubts
listed) or `not_judged` (its reason), and stores that verdict, so the Board's
post-merge judge never judges the same PR again. It reads only the primary
checkout's `.proof/`, so a worktree lane's page is published there first.

A judge is a model call with images that takes minutes, longer than the merge
hook may wait, so it runs as its own step and leaves a record:
`.proof/<PR>/judge.json`, one round per call, each bound to the sha256 of the
page it judged. `ui_proof gate` reads only that record (`evaluate`).

Rounds are capped: after `MAX_DOUBT_ROUNDS` doubts the merge goes ahead as
`doubt-unresolved`, so a lane never stalls on a judge it cannot satisfy. A doubt
the lane shows to be a false positive is recorded with its evidence as
`disputed`. `not_judged` (launcher or hub down, report unreadable) lets the
merge through and is always shown as itself, never as `ok`.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from chief import launcher_scheme
from fleet_core import hooks_state

from ui_proof import store

RECORD_NAME = "judge.json"
OK, DOUBT, NOT_JUDGED, DISPUTED = "ok", "doubt", "not_judged", "disputed"
DOUBT_UNRESOLVED = "doubt-unresolved"
# The owner's cap: three doubt rounds, then merge with the doubt shown, so a lane never stalls.
MAX_DOUBT_ROUNDS = 3
# The launcher's own judge allows the hub 300 s; gh reads and the page parse come on top.
ROUTE_TIMEOUT_S = 600.0
# A dispute's evidence is a computed-style or geometry line, not an essay.
_EVIDENCE_MAX = 500

Ask = Callable[..., Any]


@dataclass
class Reading:
    """What the gate makes of the record: the state, whether it blocks, and the lines to print."""

    state: str
    blocks: bool = False
    unknown: bool = False
    lines: List[str] = field(default_factory=list)


def page_sha(folder: Path) -> Optional[str]:
    try:
        return hashlib.sha256((folder / store.PAGE_NAME).read_bytes()).hexdigest()
    except OSError:
        return None


def load_rounds(folder: Path) -> Optional[List[dict]]:
    """The recorded rounds, `[]` when there is no record, `None` when it cannot be read."""
    path = folder / RECORD_NAME
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rounds = data.get("rounds") if isinstance(data, dict) else None
    return [r for r in rounds if isinstance(r, dict)] if isinstance(rounds, list) else None


def _save_rounds(folders: List[Path], rounds: List[dict]) -> None:
    text = json.dumps({"rounds": rounds}, indent=2)
    for folder in folders:
        hooks_state.atomic_write_text(folder / RECORD_NAME, text)


def doubt_rounds(rounds: List[dict]) -> int:
    return sum(1 for r in rounds if r.get("state") == DOUBT)


def _doubt_lines(r: dict) -> List[str]:
    return [f"DOUBT={' '.join(str(d).split())}" for d in r.get("doubts") or []]


def evaluate(folder: Path) -> Reading:
    """The gate's reading of `.proof/<PR>/judge.json` against the page as it is now."""
    sha = page_sha(folder)
    rounds = load_rounds(folder)
    if sha is None or rounds is None:
        what = "the proof page" if sha is None else RECORD_NAME
        return Reading("unknown", unknown=True, lines=["JUDGE=unknown", f"JUDGE_REASON={what} could not be read"])
    last = rounds[-1] if rounds else None
    if last is None or last.get("page_sha256") != sha:
        why = "never judged" if last is None else "the page changed since it was judged"
        return Reading("not_run", blocks=True, lines=["JUDGE=not_run", f"JUDGE_REASON={why}"])
    state = str(last.get("state") or "")
    n = doubt_rounds(rounds)
    if state == OK:
        return Reading(OK, lines=["JUDGE=ok"])
    if state == NOT_JUDGED:
        return Reading(NOT_JUDGED, lines=["JUDGE=not_judged", f"JUDGE_REASON={last.get('reason') or 'not given'}"])
    if state == DISPUTED:
        return Reading(DISPUTED, lines=["JUDGE=disputed", f"JUDGE_EVIDENCE={last.get('evidence') or ''}"])
    if state == DOUBT and n >= MAX_DOUBT_ROUNDS:
        return Reading(DOUBT_UNRESOLVED, lines=[f"JUDGE={DOUBT_UNRESOLVED}", f"JUDGE_ROUNDS={n}/{MAX_DOUBT_ROUNDS}",
                                                *_doubt_lines(last)])
    if state == DOUBT:
        return Reading(DOUBT, blocks=True, lines=["JUDGE=doubt", f"JUDGE_ROUNDS={n}/{MAX_DOUBT_ROUNDS}",
                                                  *_doubt_lines(last)])
    return Reading("unknown", unknown=True, lines=["JUDGE=unknown", f"JUDGE_REASON=a round in {RECORD_NAME} has state {state!r}"])


def _ask_launcher(repo_name: str, pr: int, issue: int, base_url: str) -> Dict[str, Any]:
    reply = launcher_scheme.request(base_url, f"/api/board/proof/{repo_name}/{pr}/judge", "POST",
                                    {"issue": issue}, timeout=ROUTE_TIMEOUT_S, origin=launcher_scheme.LANE)
    return reply if isinstance(reply, dict) else {}


def _round_from(reply: Dict[str, Any]) -> dict:
    verdict = reply.get("verdict") if isinstance(reply.get("verdict"), dict) else {}
    state = reply.get("state") or verdict.get("state")
    if state not in (OK, DOUBT, NOT_JUDGED):
        return {"state": NOT_JUDGED, "reason": f"the launcher answered state {state!r}"}
    out = {"state": state}
    for key in ("doubts", "reason", "summary", "criteria_met", "criteria_total"):
        if verdict.get(key) not in (None, "", []):
            out[key] = verdict[key]
    return out


def _call(repo_name: str, pr: int, issue: int, base_url: str, ask: Optional[Ask]) -> dict:
    try:
        return _round_from((ask or _ask_launcher)(repo_name, pr, issue, base_url))
    except urllib.error.HTTPError as exc:
        return {"state": NOT_JUDGED, "reason": f"the launcher's judge route answered HTTP {exc.code}"}
    except (OSError, ValueError) as exc:
        return {"state": NOT_JUDGED, "reason": f"the launcher could not be reached ({type(exc).__name__})"}


def _folders(repo: Path, pr: int) -> Tuple[Optional[Path], Optional[Path]]:
    local, primary = store.proof_root(repo), store.primary_root(repo)
    return (local / str(pr) if local else None), (primary / str(pr) if primary else None)


def _distinct(local: Path, primary: Optional[Path]) -> List[Path]:
    """The folders the record is written to: this checkout's, and the primary's when it is another one."""
    if primary is None or not (primary / store.PAGE_NAME).is_file() or primary.resolve() == local.resolve():
        return [local]
    return [local, primary]


def _issue_from_index(repo: Path, pr: int) -> Optional[int]:
    issue = store.index_row(repo, pr).get("issue")
    return issue if isinstance(issue, int) and not isinstance(issue, bool) and issue > 0 else None


def _print_round(rounds: List[dict], folder: Path) -> List[str]:
    reading = evaluate(folder)
    lines = [*reading.lines]
    if reading.state == DOUBT:
        lines.append("NEXT=fix each doubt in this branch, rebuild the page (`ui_proof build`), then judge again; "
                     "a false positive: `ui_proof judge --dispute \"<computed-style or geometry evidence>\"`")
    return lines + [f"JUDGE_RECORD={folder / RECORD_NAME}"]


def run(repo: Path, repo_name: str, pr: int, issue: Optional[int],
        base_url: str = launcher_scheme.DEFAULT_BASE_URL, ask: Optional[Ask] = None,
        publish: Callable[[Path, int], List[str]] = store.publish) -> Tuple[int, List[str]]:
    """Judge `.proof/<PR>/` now: `(exit, lines)`; 0 the merge may go ahead, 1 a doubt to fix, 2 a bad call."""
    local, primary = _folders(repo, pr)
    if local is None or not (local / store.PAGE_NAME).is_file():
        return 2, ["JUDGE=not_run", f"REASON=no .proof/{pr}/index.html in this checkout; run `ui_proof build` first"]
    issue = issue or _issue_from_index(repo, pr)
    if not issue:
        return 2, ["JUDGE=not_run", "REASON=no issue number: pass --issue, or build the page with --issue"]
    rounds = load_rounds(local)
    if rounds is None:
        rounds = []
    published = publish(repo, pr)
    sha = page_sha(local)
    result = _call(repo_name, pr, issue, base_url, ask)
    rounds.append({"utc": store.utc_now(), "page_sha256": sha, "issue": issue, **result})
    _save_rounds(_distinct(local, primary), rounds)
    lines = _print_round(rounds, local)
    blocks = lines[0] == "JUDGE=doubt"
    return (1 if blocks else 0), [*published, *lines]


def dispute(repo: Path, pr: int, evidence: str) -> Tuple[int, List[str]]:
    """Record the lane's evidence that the last doubt is a false positive; the gate then passes it."""
    evidence = " ".join(evidence.split())[:_EVIDENCE_MAX]
    local, primary = _folders(repo, pr)
    if local is None or not (local / store.PAGE_NAME).is_file():
        return 2, ["JUDGE=not_run", f"REASON=no .proof/{pr}/index.html in this checkout"]
    rounds = load_rounds(local)
    last = rounds[-1] if rounds else None
    if not evidence:
        return 2, ["JUDGE=not_disputed", "REASON=the evidence is empty"]
    if last is None or last.get("state") != DOUBT or last.get("page_sha256") != page_sha(local):
        return 2, ["JUDGE=not_disputed", "REASON=the last round on this page is not a doubt; judge it first"]
    rounds.append({"utc": store.utc_now(), "page_sha256": last["page_sha256"], "state": DISPUTED,
                   "doubts": last.get("doubts") or [], "evidence": evidence})
    _save_rounds(_distinct(local, primary), rounds)
    return 0, _print_round(rounds, local)
