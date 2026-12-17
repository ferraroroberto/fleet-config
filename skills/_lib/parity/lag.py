"""Detect Lite/normal PRs that fix the same thing separately, and how far one side lags the other.

    lag.py [--days 7 | --since YYYY-MM-DD] [--normal REPO] [--lite REPO]

Reads the merged PRs of the normal repo and its Lite sibling through the direct PR list API (never
the Search API, which can lag) and pairs them one-to-one by normalised title and touched paths. It
prints one line per pair with the merge lag, one line per fix/feat/refactor/perf PR merged on one
side with no counterpart named, and last the digest line:

    PARITY_LAG=pairs=<n> median_lag=<d>h unpaired=<n> [unread=<n>]
    PARITY_LAG=unknown reason=...    a list or read that could not be established; never zero

A report, never a blocker, and it files nothing: exit 0 with a line, 3 for unknown. stdlib only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import statistics
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import git_run  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from gh_issue_fetch import OWNER  # noqa: E402

from parity.check import counterpart_refs  # noqa: E402

NORMAL_REPO = "app-launcher"
LITE_REPO = "app-launcher-lite"
DEFAULT_DAYS = 7

# A `gh pr list` with file names is a few hundred rows; a minute is ample and a hung call is unknown.
GH_TIMEOUT_S = 120
# gh truncates a list silently, so a list this long may be missing older PRs.
PR_LIST_LIMIT = 600
# A counterpart often merges days after its twin: a PR is matched against the other side's PRs from
# this long before the window too, and a pair counts in the window where its later merge lands.
MATCH_MARGIN_DAYS = 14
# `gh pr list` returns newest-created first, so a list is complete for the window once its oldest
# entry was created before the window opened by this much (a PR can merge long after it opened).
CREATED_SLACK_DAYS = 7

# Title overlap that is the same change on its own (a Lite port keeps the title word for word).
TITLE_SAME = 0.8
# Looser title overlap that still counts when the two PRs touch the same files.
TITLE_LOOSE = 0.5
PATH_SAME = 0.6

# Lock-step automation, not two people fixing one thing: never a duplicate, never unpaired.
EXCLUDED_TITLE_RE = re.compile(r"\bre-?vendor", re.IGNORECASE)
# Types whose one-sided merge is worth a counterpart issue.
REPORTED_TYPES = ("fix", "feat", "refactor", "perf")

_PREFIX_RE = re.compile(r"^\s*(?P<type>[A-Za-z]+)(?:\([^)]*\))?!?:\s*")
_PR_SUFFIX_RE = re.compile(r"\s*\(#\d+\)\s*$")
_WORD_RE = re.compile(r"[a-z0-9]+")


class GhError(RuntimeError):
    """A `gh` call that did not establish its answer."""


@dataclass(frozen=True)
class Pr:
    repo: str
    number: int
    title: str
    merged_at: dt.datetime
    created_at: dt.datetime
    paths: frozenset
    body: str = ""
    closing: Tuple[int, ...] = field(default_factory=tuple)

    @property
    def ref(self) -> str:
        return f"{self.repo}#{self.number}"


@dataclass(frozen=True)
class Pair:
    normal: Pr
    lite: Pr
    title_sim: float
    path_overlap: float

    @property
    def lag(self) -> dt.timedelta:
        return abs(self.normal.merged_at - self.lite.merged_at)

    @property
    def later(self) -> dt.datetime:
        return max(self.normal.merged_at, self.lite.merged_at)


def pr_type(title: str) -> str:
    match = _PREFIX_RE.match(title)
    return match["type"].lower() if match else ""


def title_words(title: str) -> Set[str]:
    """The words of a title without its `type(scope):` prefix or trailing `(#N)`."""
    bare = _PREFIX_RE.sub("", _PR_SUFFIX_RE.sub("", title), count=1)
    return set(_WORD_RE.findall(bare.lower()))


def title_similarity(a: str, b: str) -> float:
    wa, wb = title_words(a), title_words(b)
    return len(wa & wb) / len(wa | wb) if wa | wb else 0.0


def path_overlap(a: frozenset, b: frozenset) -> float:
    """Shared files over the smaller side, since a port in one repo often adds tests the other lacks."""
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def is_pair(title_sim: float, overlap: float) -> bool:
    return title_sim >= TITLE_SAME or (title_sim >= TITLE_LOOSE and overlap >= PATH_SAME)


def pair_prs(normal: Sequence[Pr], lite: Sequence[Pr]) -> List[Pair]:
    """One-to-one pairs, best-scoring first: a PR joins at most one pair."""
    scored = []
    for n in normal:
        for li in lite:
            sim, overlap = title_similarity(n.title, li.title), path_overlap(n.paths, li.paths)
            if is_pair(sim, overlap):
                scored.append((sim + overlap, n.number, li.number, Pair(n, li, sim, overlap)))
    scored.sort(key=lambda row: (-row[0], row[1], row[2]))
    used_n: Set[int] = set()
    used_l: Set[int] = set()
    pairs = []
    for _, nn, ln, pair in scored:
        if nn in used_n or ln in used_l:
            continue
        used_n.add(nn)
        used_l.add(ln)
        pairs.append(pair)
    return pairs


def _parse_time(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse_prs(repo: str, rows: Sequence[Dict[str, Any]]) -> List[Pr]:
    prs = []
    for row in rows:
        if not row.get("mergedAt"):
            continue
        prs.append(Pr(
            repo=repo, number=int(row["number"]), title=row.get("title") or "",
            merged_at=_parse_time(row["mergedAt"]), created_at=_parse_time(row["createdAt"]),
            paths=frozenset(f["path"] for f in row.get("files") or []), body=row.get("body") or "",
            closing=tuple(int(c["number"]) for c in row.get("closingIssuesReferences") or []),
        ))
    return prs


def window_complete(rows: Sequence[Dict[str, Any]], since: dt.datetime) -> bool:
    """False when the list came back full and does not reach back far enough to hold the window."""
    if len(rows) < PR_LIST_LIMIT:
        return True
    oldest = min(_parse_time(r["createdAt"]) for r in rows)
    return oldest <= since - dt.timedelta(days=MATCH_MARGIN_DAYS + CREATED_SLACK_DAYS)


def _gh_json(args: Sequence[str]) -> Any:
    try:
        proc = git_run.run_gh(list(args), timeout=GH_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise GhError(f"gh {args[0]} did not run: {exc}") from exc
    if proc.returncode != 0:
        raise GhError((proc.stderr or proc.stdout or f"gh {args[0]} failed").strip().splitlines()[0])
    try:
        return json.loads(proc.stdout or "[]")
    except ValueError as exc:
        raise GhError(f"unparseable gh output: {exc}") from exc


def fetch_merged(repo: str) -> List[Dict[str, Any]]:
    return _gh_json(["pr", "list", "--repo", f"{OWNER}/{repo}", "--state", "merged", "--limit", str(PR_LIST_LIMIT),
                     "--json", "number,title,mergedAt,createdAt,body,files,closingIssuesReferences"])


def fetch_open_issue_bodies(repo: str) -> List[Dict[str, Any]]:
    return _gh_json(["issue", "list", "--repo", f"{OWNER}/{repo}", "--state", "open", "--limit", "300",
                     "--json", "number,body"])


def fetch_issue_body(repo: str, number: int) -> str:
    data = _gh_json(["issue", "view", str(number), "--repo", f"{OWNER}/{repo}", "--json", "body"])
    return (data.get("body") or "") if isinstance(data, dict) else ""


def slug(repo: str) -> str:
    return f"{OWNER}/{repo}".lower()


def named_counterparts(texts: Sequence[str], own_repo: str) -> Set[Tuple[str, int]]:
    return set(counterpart_refs(texts, slug(own_repo)))


@dataclass
class Report:
    since: dt.datetime
    pairs: List[Pair]
    unpaired: List[Pr]
    unread: List[Pr]
    excluded: int

    @property
    def median_lag_hours(self) -> Optional[float]:
        lags = [p.lag.total_seconds() / 3600 for p in self.pairs]
        return statistics.median(lags) if lags else None

    def digest_line(self) -> str:
        median = self.median_lag_hours
        parts = [f"pairs={len(self.pairs)}", f"median_lag={'none' if median is None else f'{median:.0f}h'}",
                 f"unpaired={len(self.unpaired)}"]
        if self.unread:
            parts.append(f"unread={len(self.unread)}")
        return "PARITY_LAG=" + " ".join(parts)


def find_unpaired(candidates: Sequence[Pr], covered: Set[Tuple[str, int]],
                  read_issue=fetch_issue_body) -> Tuple[List[Pr], List[Pr]]:
    """`(unpaired, unread)`: reported PRs with no counterpart named, and those whose closing issue could not be read.

    A counterpart is named on a `counterpart`/`parity` line of the PR, its closing issue, or any open
    issue or window PR of the other side that points back (the side filed later often carries the only link).
    """
    unpaired: List[Pr] = []
    unread: List[Pr] = []
    for pr in candidates:
        own = slug(pr.repo)
        sibling = slug(LITE_REPO if pr.repo == NORMAL_REPO else NORMAL_REPO)
        texts = [pr.body]
        failed = False
        for number in pr.closing:
            try:
                texts.append(read_issue(pr.repo, number))
            except GhError:
                failed = True
        named = {ref for ref in named_counterparts(texts, pr.repo) if ref[0] == sibling}
        pointed_at = {(own, pr.number)} | {(own, n) for n in pr.closing}
        if named or pointed_at & covered:
            continue
        (unread if failed else unpaired).append(pr)
    return unpaired, unread


def build_report(normal_rows: Sequence[Dict[str, Any]], lite_rows: Sequence[Dict[str, Any]],
                 open_issues: Dict[str, List[Dict[str, Any]]], since: dt.datetime,
                 read_issue=fetch_issue_body) -> Report:
    margin = since - dt.timedelta(days=MATCH_MARGIN_DAYS)
    normal_all = [p for p in parse_prs(NORMAL_REPO, normal_rows) if p.merged_at >= margin]
    lite_all = [p for p in parse_prs(LITE_REPO, lite_rows) if p.merged_at >= margin]
    kept_n = [p for p in normal_all if not EXCLUDED_TITLE_RE.search(p.title)]
    kept_l = [p for p in lite_all if not EXCLUDED_TITLE_RE.search(p.title)]
    excluded = sum(1 for p in normal_all + lite_all if p.merged_at >= since) - sum(
        1 for p in kept_n + kept_l if p.merged_at >= since)

    all_pairs = pair_prs(kept_n, kept_l)
    pairs = [p for p in all_pairs if p.later >= since]
    matched = {(p.normal.repo, p.normal.number) for p in all_pairs} | {(p.lite.repo, p.lite.number) for p in all_pairs}
    candidates = [p for p in kept_n + kept_l
                  if p.merged_at >= since and (p.repo, p.number) not in matched and pr_type(p.title) in REPORTED_TYPES]

    covered: Set[Tuple[str, int]] = set()
    for repo, other in ((NORMAL_REPO, LITE_REPO), (LITE_REPO, NORMAL_REPO)):
        texts = [p.body for p in (kept_n if repo == NORMAL_REPO else kept_l)]
        texts += [i.get("body") or "" for i in open_issues.get(repo, [])]
        covered |= {ref for ref in named_counterparts(texts, repo) if ref[0] == slug(other)}
    unpaired, unread = find_unpaired(candidates, covered, read_issue)
    return Report(since, sorted(pairs, key=lambda p: p.later), unpaired, unread, excluded)


def run(since: dt.datetime) -> Report:
    """Read both repos and report; raises GhError when a list could not be established."""
    rows = {repo: fetch_merged(repo) for repo in (NORMAL_REPO, LITE_REPO)}
    for repo, repo_rows in rows.items():
        if not window_complete(repo_rows, since):
            raise GhError(f"{repo}: the {PR_LIST_LIMIT} newest merged PRs do not reach back to the window")
    open_issues = {repo: fetch_open_issue_bodies(repo) for repo in (NORMAL_REPO, LITE_REPO)}
    return build_report(rows[NORMAL_REPO], rows[LITE_REPO], open_issues, since)


def _hours(delta: dt.timedelta) -> str:
    hours = round(delta.total_seconds() / 3600)
    return f"{hours // 24}d {hours % 24}h"


def render(report: Report) -> List[str]:
    lines = []
    for p in report.pairs:
        first = "normal" if p.normal.merged_at <= p.lite.merged_at else "lite"
        lines.append(f"PAIR {p.normal.ref} <-> {p.lite.ref} lag={_hours(p.lag)} first={first} "
                     f"title={p.title_sim:.2f} paths={p.path_overlap:.2f}")
    lines += [f"UNPAIRED {p.ref} no counterpart named: {p.title}" for p in report.unpaired]
    lines += [f"UNREAD {p.ref} a closing issue could not be read: {p.title}" for p in report.unread]
    lines.append(report.digest_line())
    return lines


def digest_line(since: dt.datetime) -> str:
    """The one `PARITY_LAG=` line for a window; a read that failed is its own `unknown` state."""
    try:
        return run(since).digest_line()
    except (GhError, KeyError, ValueError) as exc:
        return f"PARITY_LAG=unknown reason={exc}"


def main(argv: Optional[Sequence[str]] = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Report Lite/normal PRs that fix the same thing separately.")
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--days", type=int, default=DEFAULT_DAYS, help="window length ending now (default 7)")
    window.add_argument("--since", help="window start, YYYY-MM-DD (UTC)")
    args = parser.parse_args(argv)
    if args.since:
        since = dt.datetime.fromisoformat(args.since).replace(tzinfo=dt.timezone.utc)
    else:
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=args.days)
    try:
        lines = render(run(since))
    except (GhError, KeyError, ValueError) as exc:
        print(f"PARITY_LAG=unknown reason={exc}")
        return 3
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
