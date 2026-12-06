"""Report whether an issue's counterpart in a sibling repo is still open.

    check.py <repo>#<N>            a bare repo name, or owner/name#N

A counterpart is an issue in ANOTHER repo linked by a line that says `counterpart` or `parity`:
in this issue's body or comments, or in the sibling's own body naming this issue, since often only
the later-filed side carries the link. Those are found two ways: GitHub's cross-reference timeline
(URLs and `owner/name#N`) and an issue search (a bare `name#N`, which GitHub never cross-references).
Every state is then read from the issue itself, never from the search index.

The last line is one of:
    PARITY=none               no counterpart is linked
    PARITY=done               every linked counterpart is closed
    PARITY=open <ref>...      these counterparts are open
    PARITY=unknown reason=..  a counterpart, or the search for one, could not be read; never `done`

A report, never a blocker: exit 0 for none/done/open, 3 for unknown. stdlib only.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import git_run  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from gh_issue_fetch import OWNER  # noqa: E402

# A `gh` read of one issue or its timeline is a short lookup; past this it is unreadable.
GH_TIMEOUT_S = 60

# (`owner/name` lower-case, since GitHub matches slugs without regard to case; issue number)
Ref = Tuple[str, int]

_WORDING_RE = re.compile(r"\b(?:counterparts?|parity)\b", re.IGNORECASE)
_URL_RE = re.compile(r"https://github\.com/(?P<slug>[\w.-]+/[\w.-]+)/(?P<kind>issues|pull)/(?P<num>\d+)")
_SHORT_RE = re.compile(r"(?<![\w./#-])(?:(?P<owner>[\w-]+)/)?(?P<name>[A-Za-z][\w.-]*)#(?P<num>\d+)\b")
_ARG_RE = re.compile(r"^(?:(?P<owner>[\w-]+)/)?(?P<name>[\w.-]+)#(?P<num>\d+)$")


class GhError(RuntimeError):
    """A `gh` call that did not establish its answer."""


def _gh(args: Sequence[str]) -> str:
    try:
        proc = git_run.run_gh(list(args), timeout=GH_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise GhError(f"gh {args[0]} did not run: {exc}") from exc
    if proc.returncode != 0:
        raise GhError((proc.stderr or proc.stdout or f"gh {args[0]} failed").strip().splitlines()[0])
    return proc.stdout


def line_refs(line: str) -> List[Ref]:
    """Every issue a line names with its repo: URLs, `owner/name#N` and `name#N`. A bare `#N` and a
    `/pull/` URL name no sibling issue."""
    refs = [(m["slug"].lower(), int(m["num"])) for m in _URL_RE.finditer(line) if m["kind"] == "issues"]
    for match in _SHORT_RE.finditer(_URL_RE.sub(" ", line)):
        if match["name"].lower() != "pr":
            refs.append((f"{match['owner'] or OWNER}/{match['name']}".lower(), int(match["num"])))
    return refs


def counterpart_refs(texts: Sequence[str], own_slug: str) -> List[Ref]:
    """Other-repo issues named on a counterpart/parity line of any text, first mention first."""
    refs: Dict[Ref, None] = {}
    for text in texts:
        for line in (text or "").splitlines():
            if _WORDING_RE.search(line):
                refs.update((ref, None) for ref in line_refs(line) if ref[0] != own_slug)
    return list(refs)


def _linking(rows: str, own: Ref) -> List[Ref]:
    """The refs of `{repo, number, body}` rows (one JSON object per line) in another repo whose
    body calls `own` its counterpart."""
    found: List[Ref] = []
    try:
        for row in (json.loads(line) for line in rows.splitlines() if line.strip()):
            ref = (row["repo"].lower(), int(row["number"]))
            if ref[0] != own[0] and own in counterpart_refs([row.get("body") or ""], ref[0]):
                found.append(ref)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise GhError(f"unparseable gh output: {exc}") from exc
    return found


def from_timeline(own: Ref) -> List[Ref]:
    return _linking(_gh([
        "api", f"repos/{own[0]}/issues/{own[1]}/timeline", "--paginate", "--jq",
        '.[] | select(.event=="cross-referenced") | .source.issue | select(.pull_request==null)'
        " | {repo: .repository.full_name, number, body}",
    ]), own)


def from_search(own: Ref) -> List[Ref]:
    owner, name = own[0].split("/")
    return _linking(_gh([
        "search", "issues", f'"{name}#{own[1]}"', "--owner", owner, "--match", "body", "--limit", "30",
        "--json", "repository,number,body", "--jq",
        ".[] | {repo: .repository.nameWithOwner, number, body}",
    ]), own)


def _view(ref: Ref, fields: str) -> Dict[str, Any]:
    out = _gh(["issue", "view", str(ref[1]), "--repo", ref[0], "--json", fields])
    try:
        data = json.loads(out)
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except ValueError as exc:
        raise GhError(f"unparseable gh issue view output: {exc}") from exc
    return data


def _state(ref: Ref) -> Optional[str]:
    """`OPEN` or `CLOSED`; None when the number turns out to be a pull request, not an issue."""
    data = _view(ref, "state,url")
    if "/pull/" in str(data.get("url", "")):
        return None
    state = data.get("state")
    if state not in ("OPEN", "CLOSED"):
        raise GhError(f"unrecognized state {state!r}")
    return state


def _show(ref: Ref) -> str:
    return f"{ref[0]}#{ref[1]}"


def check(own: Ref) -> str:
    """The `PARITY=` line for one issue."""
    try:
        issue = _view(own, "body,comments,labels")
        texts = [issue.get("body") or ""] + [c.get("body") or "" for c in issue.get("comments") or []]
        labelled = any("parity" in str(label.get("name", "")).lower() for label in issue.get("labels") or [])
    except GhError as exc:
        return f"PARITY=unknown reason=the issue could not be read: {exc}"

    unread: List[str] = []
    refs: Dict[Ref, None] = dict.fromkeys(counterpart_refs(texts, own[0]))
    searched = True
    for source, find in (("timeline", from_timeline), ("search", from_search)):
        try:
            refs.update(dict.fromkeys(find(own)))
        except GhError as exc:
            searched = False
            unread.append(f"sibling links to this issue ({source}): {exc}")

    states: Dict[Ref, str] = {}
    for ref in refs:
        try:
            state = _state(ref)
        except GhError as exc:
            unread.append(f"{_show(ref)}: {exc}")
            continue
        if state is not None:
            states[ref] = state

    still_open = [_show(ref) for ref, state in states.items() if state == "OPEN"]
    if still_open:
        tail = f" (also unread: {'; '.join(unread)})" if unread else ""
        return f"PARITY=open {' '.join(still_open)}{tail}"
    if unread:
        return f"PARITY=unknown reason={'; '.join(unread)}"
    if states:
        return "PARITY=done"
    if labelled and searched:
        return "PARITY=unknown reason=the issue carries a parity label but links no counterpart"
    return "PARITY=none"


def main(argv: Optional[Sequence[str]] = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Report an issue's sibling counterpart state.")
    parser.add_argument("issue", help="<repo>#<N> or <owner/name>#<N>")
    args = parser.parse_args(argv)
    match = _ARG_RE.match(args.issue)
    if not match:
        parser.error(f"expected <repo>#<N>, got {args.issue!r}")
    line = check((f"{match['owner'] or OWNER}/{match['name']}".lower(), int(match["num"])))
    print(line)
    return 3 if line.startswith("PARITY=unknown") else 0


if __name__ == "__main__":
    raise SystemExit(main())
