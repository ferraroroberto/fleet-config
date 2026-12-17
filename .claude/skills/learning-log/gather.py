"""Gather + bucket + stat the fleet's GitHub work stream for /learning-log.

The deterministic half of the redesigned skill. It reads the fleet's merged PRs
and closed issues **per repo** (REST `gh pr list` / `gh issue list` — not the
rate-limited cross-repo search; each list is capped at PER_REPO_LIST_LIMIT items
and the repo list at REPO_LIST_LIMIT, see below), buckets each item by work type, computes exact productivity stats
(no LLM), and partitions the items into per-bucket files for the Sonnet
sub-agents to mine for insight.

It does NOT narrate — that's the orchestrator's scatter-gather over Sonnet
sub-agents (see SKILL.md). It reads **no source code**, only the GitHub work
stream. Stdlib + `gh` only. Whether what shipped is used is usage_outcome.py's private
job; this module only hands it the window's feature PRs (features.json).

Subcommands:

  gather   --since YYYY-MM-DD (optional; else ledger last-run-at; else 7 days)
           Writes <out-dir>/stats.md, <out-dir>/bucket-<slug>.md per non-empty
           bucket, <out-dir>/prior-horizon.md and <out-dir>/features.json; prints
           a parseable manifest (SINCE / OUT_DIR / STATS_FILE / FEATURES_FILE /
           TOTALS / one BUCKET= line per bucket)
           the orchestrator dispatches sub-agents from.

  assemble-ledger --repo OWNER/NAME --horizon-file F --discoveries-file F --out F
           Reads the prior kind=learning ledger, preserves its durable archive,
           prepends this run's dated discoveries, swaps in the new horizon, and
           stamps last-run-at — emitting the ledger body for audit_issue upsert.

Window anchors to the ledger's last-run-at so a missed run widens the next.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import subprocess
import sys
from pathlib import Path

HELPER = Path(__file__).resolve().parents[3] / "skills" / "_lib" / "audit_issue.py"

sys.path.insert(0, str(HELPER.parent))
import git_run  # noqa: E402
from audit_ledger.audit_issue_client import run_audit_issue  # noqa: E402
from fleet_core import runtime_files  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from parity import lag as parity_lag  # noqa: E402

ensure_utf8_stdio()

# `audit_issue.py get` is one `gh issue list` plus a body read for a single kind. A stated
# guess, not a measured bound: a minute is ample for two small API calls, and it fails the
# ledger read (which `gather` treats as best-effort) instead of stalling the weekly run.
AUDIT_ISSUE_GET_TIMEOUT_S = 60

ARCHIVE_HEADER = "## Decision / discovery archive"
HORIZON_HEADER = "## Horizon → next week"
# Bounds the archive so the ledger body never approaches GitHub's 65,536-char
# issue-body ceiling: at ~12 new bullets/week the archive
# would otherwise grow unbounded (94 bullets / 32.7k chars and counting on the
# live ledger). 150 bullets is comfortably wide (~2.5 years at the 12/week
# cap) while keeping the body well under the limit even before dedup trims it
# further.
ARCHIVE_CAP = 150
# `gh ... list --limit` caps, stated bounds rather than measured ones. The
# window is NOT uncapped: a repo with more merged PRs / closed issues than
# PER_REPO_LIST_LIMIT, or an owner with more public repos than REPO_LIST_LIMIT,
# is truncated by `gh`, so a `--since` backfill can under-count; `gh` says
# nothing, so `_warn_if_capped` prints one stderr line per full list.
# 400 per repo is generous for one weekly window; 200 repos is well above the
# fleet's size.
PER_REPO_LIST_LIMIT = 400
REPO_LIST_LIMIT = 200
# The fleet architecture map regenerated weekly by /system-map (cross-linked, not owned here).
FLEET_MAP_URL = "https://github.com/ferraroroberto/fleet-config/blob/main/architecture/system-map.png"

# Canonical work-type buckets, in display order. PR titles are conventional-
# commit prefixed; issues carry type labels, and an issue title is often prefixed
# by area instead. Both map onto the same set so a bucket shows PRs and issues
# together.
BUCKETS = [
    "Features & enhancements",
    "Bug fixes",
    "Chores & maintenance",
    "Documentation",
    "Refactors",
    "Tooling, CI & perf",
    "Other",
]
_PREFIX_BUCKET = {
    "feat": "Features & enhancements", "feature": "Features & enhancements",
    "fix": "Bug fixes", "bug": "Bug fixes", "hotfix": "Bug fixes",
    "chore": "Chores & maintenance", "build": "Chores & maintenance", "deps": "Chores & maintenance",
    "docs": "Documentation", "doc": "Documentation",
    "refactor": "Refactors",
    "perf": "Tooling, CI & perf", "test": "Tooling, CI & perf",
    "ci": "Tooling, CI & perf", "style": "Tooling, CI & perf",
}
_TYPE_LABEL_BUCKET = {
    "bug": "Bug fixes", "security": "Bug fixes",
    "enhancement": "Features & enhancements",
    "chore": "Chores & maintenance",
    "documentation": "Documentation", "docs": "Documentation",
    "refactor": "Refactors",
    "perf": "Tooling, CI & perf", "test": "Tooling, CI & perf",
}
# Audit category labels say what was found, not the type of work, so they only
# decide when an issue carries no type label.
_CATEGORY_LABEL_BUCKET = {
    "claude-md-drift": "Chores & maintenance", "stale": "Chores & maintenance",
    "maintainability": "Refactors", "duplication": "Refactors",
}


# ---- pure helpers (unit-tested without gh) --------------------------------

def parse_last_run(body: str) -> str | None:
    m = re.search(r"last-run-at:\s*(\d{4}-\d{2}-\d{2})", body or "")
    return m.group(1) if m else None


def resolve_since(arg: str | None, prior_body: str, today: _dt.date) -> tuple[str, str]:
    """(since, source) — explicit arg → ledger last-run-at → trailing 7 days."""
    if arg:
        return arg, "arg"
    last = parse_last_run(prior_body)
    if last:
        return last, "ledger"
    return (today - _dt.timedelta(days=7)).isoformat(), "default"


def slice_section(text: str, header: str) -> str:
    idx = (text or "").find(header)
    if idx == -1:
        return ""
    rest = text[idx + len(header):]
    end = rest.find("\n## ")
    return (rest if end == -1 else rest[:end]).strip()


def _bullet_lines(section: str) -> list[str]:
    return [ln.strip() for ln in (section or "").splitlines() if ln.strip().startswith(("-", "*"))]


def dated_discovery_bullets(discoveries: str, today: str, cap: int = 12) -> list[str]:
    out: list[str] = []
    for ln in _bullet_lines(discoveries)[:cap]:
        content = ln.lstrip("-*").strip()
        if content:
            out.append(f"- {today}: {content}")
    return out


def extract_archive_bullets(prior_body: str) -> list[str]:
    return _bullet_lines(slice_section(prior_body, ARCHIVE_HEADER))


def _dedupe_bullets(bullets: list[str]) -> list[str]:
    """Drop repeat content, keeping the first (most recent) occurrence.

    Bullets are compared on their text after any leading `- YYYY-MM-DD: `
    date stamp, so the same discovery re-surfacing in a later run collapses
    onto its newest dated entry instead of accumulating duplicates forever.
    """
    seen: set[str] = set()
    out: list[str] = []
    for b in bullets:
        content = re.sub(r"^-\s*\d{4}-\d{2}-\d{2}:\s*", "", b).strip().lower()
        if content in seen:
            continue
        seen.add(content)
        out.append(b)
    return out


def window_archive(discoveries_bullets: list[str], prior_archive_bullets: list[str],
                    cap: int = ARCHIVE_CAP) -> list[str]:
    """This run's dated discoveries + the prior archive, deduped and capped
    to the newest `cap` bullets so the ledger body stops growing unbounded."""
    return _dedupe_bullets(discoveries_bullets + prior_archive_bullets)[:cap]


def build_ledger_body(prior_body: str, today: str, horizon: str, discoveries: str) -> str:
    horizon_md = "\n".join(_bullet_lines(horizon)) or "- [ ] (none captured this run)"
    archive = window_archive(dated_discovery_bullets(discoveries, today),
                             extract_archive_bullets(prior_body))
    archive_md = "\n".join(archive) if archive else "- (nothing archived yet)"
    return (
        "<!-- learning-log-state -->\n"
        f"last-run-at: {today}\n\n"
        "# Learning log — fleet\n\n"
        "The fleet's weekly learning journal — what shipped, what we learned, and "
        "what's next — from merged PRs + closed issues across the **public** repos, "
        "mined per work-type bucket by `/learning-log`. The week-by-week narrative + "
        "productivity tables live in this issue's comments; this body is the durable "
        "archive + the live horizon. One canonical issue (durable knowledge lands here, "
        "not in `docs/`).\n\n"
        f"**Fleet map:** [architecture / system map]({FLEET_MAP_URL}) — the roadmap this "
        "journey moves across, regenerated weekly by `/system-map`.\n\n"
        f"## Horizon → next week (set {today})\n{horizon_md}\n\n"
        f"{ARCHIVE_HEADER}\n{archive_md}\n"
    )


def _type_prefix(title: str) -> str:
    m = re.match(r"\s*([a-z]+)(?:\([^)]*\))?!?:", title or "", re.I)
    return m.group(1).lower() if m else ""


def pr_bucket(title: str) -> str:
    return _PREFIX_BUCKET.get(_type_prefix(title), "Other")


def issue_bucket(labels: list[str], title: str) -> str:
    """Type label, else audit category label, else the title prefix."""
    for table in (_TYPE_LABEL_BUCKET, _CATEGORY_LABEL_BUCKET):
        for lb in labels:
            if lb in table:
                return table[lb]
    return pr_bucket(title)


def _slug(bucket: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", bucket.lower()).strip("-")


def compute_stats(prs: list[dict], issues: list[dict]) -> dict:
    """Per-repo and per-bucket counts + LOC, plus grand totals. Pure."""
    repos: dict[str, dict] = {}
    buckets: dict[str, dict] = {b: {"prs": 0, "issues": 0, "add": 0, "del": 0} for b in BUCKETS}

    def repo_row(name: str) -> dict:
        return repos.setdefault(name, {"prs": 0, "issues": 0, "add": 0, "del": 0})

    for p in prs:
        r = repo_row(p["repo"]); b = buckets[p["bucket"]]
        add, dele = int(p.get("additions") or 0), int(p.get("deletions") or 0)
        r["prs"] += 1; r["add"] += add; r["del"] += dele
        b["prs"] += 1; b["add"] += add; b["del"] += dele
    for i in issues:
        repo_row(i["repo"])["issues"] += 1
        buckets[i["bucket"]]["issues"] += 1

    total = {"prs": len(prs), "issues": len(issues),
             "add": sum(int(p.get("additions") or 0) for p in prs),
             "del": sum(int(p.get("deletions") or 0) for p in prs)}
    return {"repos": repos, "buckets": buckets, "total": total}


def _fmt_loc(n: int) -> str:
    return f"{n/1000:.1f}k" if n >= 1000 else str(n)


def render_stats(stats: dict, since: str, today: str) -> str:
    total = stats["total"]
    lines = [
        f"## \U0001f4ca Productivity — {since} → {today}",
        "",
        f"**Grand total:** {total['prs']} merged PRs · {total['issues']} closed issues "
        f"· +{_fmt_loc(total['add'])} / −{_fmt_loc(total['del'])} LOC across "
        f"{sum(1 for r in stats['repos'].values() if r['prs'] or r['issues'])} active repos.",
        "",
        "### By project (most active first)",
        "",
        "| Project | PRs | Issues | +LOC | −LOC |",
        "|---|--:|--:|--:|--:|",
        f"| **TOTAL** | **{total['prs']}** | **{total['issues']}** | **+{_fmt_loc(total['add'])}** | **−{_fmt_loc(total['del'])}** |",
    ]
    for name, r in sorted(stats["repos"].items(), key=lambda kv: (-kv[1]["prs"], -kv[1]["issues"], kv[0])):
        if not (r["prs"] or r["issues"]):
            continue
        lines.append(f"| {name} | {r['prs']} | {r['issues']} | +{_fmt_loc(r['add'])} | −{_fmt_loc(r['del'])} |")

    lines += ["", "### By work type", "", "| Bucket | PRs | Issues | +LOC | −LOC |", "|---|--:|--:|--:|--:|"]
    for b in BUCKETS:
        d = stats["buckets"][b]
        if not (d["prs"] or d["issues"]):
            continue
        lines.append(f"| {b} | {d['prs']} | {d['issues']} | +{_fmt_loc(d['add'])} | −{_fmt_loc(d['del'])} |")
    return "\n".join(lines) + "\n"


# ---- gh plumbing ----------------------------------------------------------

def _gh_json(args: list[str]) -> list | dict | None:
    """Parsed ``gh`` JSON, or ``None`` when the call failed.

    ``None`` is deliberately not ``[]``: an empty list is a real answer ("zero
    PRs"), a failed call is an unknown, and folding one into the other
    published "0 PRs" for a repo that was never read.
    """
    try:
        proc = git_run.run_gh(args, timeout=git_run.GH_LIST_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"gh {' '.join(args[:3])}… failed: {exc}", file=sys.stderr)
        return None
    if proc.returncode != 0:
        print(f"gh {' '.join(args[:3])}… exit {proc.returncode}: {proc.stderr.strip()[:160]}", file=sys.stderr)
        return None
    try:
        return json.loads(proc.stdout or "[]")
    except ValueError:
        print(f"gh {' '.join(args[:3])}… returned unparseable JSON", file=sys.stderr)
        return None


def _warn_if_capped(data: list | dict | None, cap: int, what: str) -> None:
    """One stderr line when a ``gh ... --limit cap`` list came back full: ``gh``
    truncates silently, so a full list means the counts may be short."""
    if isinstance(data, list) and len(data) >= cap:
        print(f"{what}: hit the --limit {cap} cap, counts may be short", file=sys.stderr)


def list_repos(owner: str) -> list[str] | None:
    """Public repo names, or ``None`` when the enumeration itself failed."""
    # Public repos only — the learning log + its stats are published in a public
    # ledger issue, so private-repo activity (and its names) is never in scope.
    data = _gh_json(["repo", "list", owner, "--no-archived", "--source", "--visibility", "public",
                     "--limit", str(REPO_LIST_LIMIT), "--json", "name"])
    _warn_if_capped(data, REPO_LIST_LIMIT, f"{owner} repo list")
    return [r["name"] for r in data] if isinstance(data, list) else None


def gather_repo(owner: str, repo: str, since: str) -> tuple[list[dict], list[dict]] | None:
    """This repo's window, or ``None`` when either ``gh`` read failed."""
    full = f"{owner}/{repo}"
    prs_raw = _gh_json(["pr", "list", "--repo", full, "--state", "merged", "--limit", str(PER_REPO_LIST_LIMIT),
                        "--json", "number,title,additions,deletions,labels,mergedAt,url"])
    issues_raw = _gh_json(["issue", "list", "--repo", full, "--state", "closed", "--limit", str(PER_REPO_LIST_LIMIT),
                           "--json", "number,title,labels,closedAt,url"])
    _warn_if_capped(prs_raw, PER_REPO_LIST_LIMIT, f"{full} merged PRs")
    _warn_if_capped(issues_raw, PER_REPO_LIST_LIMIT, f"{full} closed issues")
    if not isinstance(prs_raw, list) or not isinstance(issues_raw, list):
        return None
    prs = []
    for p in prs_raw:
        if (p.get("mergedAt") or "")[:10] < since:
            continue
        prs.append({"repo": repo, "number": p["number"], "title": p.get("title", ""),
                    "additions": p.get("additions"), "deletions": p.get("deletions"),
                    "url": p.get("url"), "merged_at": p.get("mergedAt"),
                    "bucket": pr_bucket(p.get("title", ""))})
    issues = []
    for i in issues_raw:
        if (i.get("closedAt") or "")[:10] < since:
            continue
        labels = [l.get("name", "") for l in (i.get("labels") or [])]
        issues.append({"repo": repo, "number": i["number"], "title": i.get("title", ""),
                       "labels": labels, "url": i.get("url"),
                       "bucket": issue_bucket(labels, i.get("title", ""))})
    return prs, issues


def write_bucket_files(out_dir: Path, prs: list[dict], issues: list[dict]) -> list[tuple[str, str, int, int, Path]]:
    """One file per non-empty bucket; returns (bucket, slug, n_prs, n_issues, path)."""
    manifest = []
    for bucket in BUCKETS:
        bp = [p for p in prs if p["bucket"] == bucket]
        bi = [i for i in issues if i["bucket"] == bucket]
        if not (bp or bi):
            continue
        slug = _slug(bucket)
        path = out_dir / f"bucket-{slug}.md"
        lines = [f"# Bucket: {bucket}", f"_{len(bp)} merged PRs, {len(bi)} closed issues_", "", "## Merged PRs"]
        for p in sorted(bp, key=lambda x: -((x.get("additions") or 0) + (x.get("deletions") or 0))):
            lines.append(f"- [{p['repo']}#{p['number']}] {p['title']} (+{p.get('additions') or 0}/-{p.get('deletions') or 0})")
        lines += ["", "## Closed issues"]
        for i in bi:
            tag = f" [{','.join(i['labels'])}]" if i["labels"] else ""
            lines.append(f"- [{i['repo']}#{i['number']}] {i['title']}{tag}")
        runtime_files.save_text(path, "\n".join(lines) + "\n", encoding="utf-8")
        manifest.append((bucket, slug, len(bp), len(bi), path))
    return manifest


def write_features_file(out_dir: Path, prs: list[dict]) -> Path:
    """The window's feature PRs, the input of usage_outcome.py's private report."""
    path = out_dir / "features.json"
    features = [{key: p.get(key) for key in ("repo", "number", "title", "url", "merged_at")}
                for p in prs if p["bucket"] == BUCKETS[0]]
    runtime_files.save_text(path, json.dumps(features, indent=2) + "\n", encoding="utf-8")
    return path


def read_ledger_body(repo: str, *, required: bool = False) -> str:
    """The prior ledger's body, or `""` when there is none yet.

    A transient `audit_issue.py get` failure (gh auth / rate-limit / network)
    is swallowed and reported to stderr by default -- `gather` treats a
    stale-but-not-wiped prior as an acceptable best-effort fallback for
    `since`/horizon display. Pass `required=True` to re-raise instead: a
    caller that is about to *overwrite* the ledger (`assemble-ledger`) must
    not treat a failed read the same as "no ledger exists yet", or it
    replaces the durable archive with an empty one on a single flaky call."""
    try:
        raw = run_audit_issue(HELPER, "get", "--repo", repo, "--kind", "learning", timeout=AUDIT_ISSUE_GET_TIMEOUT_S)
        return json.loads(raw or "{}").get("body") or ""
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        if required:
            raise
        print(f"ledger get failed: {exc}", file=sys.stderr)
    return ""


def cmd_gather(args) -> int:
    today = _dt.date.today().isoformat()
    prior_body = read_ledger_body(args.repo)
    since, source = resolve_since(args.since, prior_body, _dt.date.today())

    out_dir = Path(args.out_dir or (Path(__import__("tempfile").gettempdir()) / f"learning-log-{today}"))
    runtime_files.make_dirs(out_dir, parents=True, exist_ok=True)

    repos = list_repos(args.owner)
    if repos is None:
        # No repo list means no stats at all -- never publish a zero-repo run.
        print(f"repo enumeration for {args.owner} failed; nothing gathered", file=sys.stderr)
        return 3
    all_prs: list[dict] = []
    all_issues: list[dict] = []
    failed_repos: list[str] = []
    for repo in repos:
        result = gather_repo(args.owner, repo, since)
        if result is None:
            failed_repos.append(repo)
            continue
        prs, issues = result
        all_prs += prs
        all_issues += issues
        if prs or issues:
            print(f"  {repo}: {len(prs)} PRs, {len(issues)} issues", file=sys.stderr)

    stats = compute_stats(all_prs, all_issues)
    stats_md = render_stats(stats, since, today)
    if failed_repos:
        stats_md += (f"\n_Incomplete: {len(failed_repos)} of {len(repos)} repos could not be read "
                     f"and are not counted: {', '.join(failed_repos)}._\n")
    if {parity_lag.NORMAL_REPO, parity_lag.LITE_REPO} <= set(repos):
        window_start = _dt.datetime.fromisoformat(since).replace(tzinfo=_dt.timezone.utc)
        stats_md += ("\n**Lite/normal parity** (same change merged separately in both repos): "
                     f"`{parity_lag.digest_line(window_start)}`\n")
    stats_file = out_dir / "stats.md"
    runtime_files.save_text(stats_file, stats_md, encoding="utf-8")

    runtime_files.save_text(out_dir / "prior-horizon.md",
        slice_section(prior_body, HORIZON_HEADER) or "(none — first run, no prior horizon to grade)",
        encoding="utf-8")

    manifest = write_bucket_files(out_dir, all_prs, all_issues)
    features_file = write_features_file(out_dir, all_prs)
    public_repos_file = out_dir / "public-repos.txt"
    runtime_files.save_text(public_repos_file, "".join(f"{name}\n" for name in repos), encoding="utf-8")

    t = stats["total"]
    print(f"SINCE={since}")
    print(f"SINCE_SOURCE={source}")
    print(f"OUT_DIR={out_dir}")
    print(f"STATS_FILE={stats_file}")
    print(f"FEATURES_FILE={features_file}")
    print(f"PUBLIC_REPOS_FILE={public_repos_file}")
    print(f"PRIOR_HORIZON_FILE={out_dir / 'prior-horizon.md'}")
    print(f"TOTALS=PRs={t['prs']} issues={t['issues']} add={t['add']} del={t['del']} repos={len(repos)} failed_repos={len(failed_repos)}")
    if failed_repos:
        print(f"FAILED_REPOS={','.join(failed_repos)}")
    for bucket, slug, npr, nis, path in manifest:
        print(f"BUCKET={slug}|{bucket}|prs={npr}|issues={nis}|file={path}")
    print()
    print(stats_md)
    return 0


def cmd_assemble_ledger(args) -> int:
    today = _dt.date.today().isoformat()
    try:
        prior_body = read_ledger_body(args.repo, required=True)
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        print(f"assemble-ledger: could not read the prior ledger, refusing to "
              f"overwrite the archive: {exc}", file=sys.stderr)
        return 3
    horizon = Path(args.horizon_file).read_text(encoding="utf-8") if args.horizon_file else ""
    discoveries = Path(args.discoveries_file).read_text(encoding="utf-8") if args.discoveries_file else ""
    body = build_ledger_body(prior_body, today, horizon, discoveries)
    runtime_files.save_text(Path(args.out), body, encoding="utf-8")
    print(args.out)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Gather + bucket + stat the fleet work stream for /learning-log.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("gather")
    g.add_argument("--since")
    g.add_argument("--owner", default="ferraroroberto")
    g.add_argument("--repo", default="ferraroroberto/fleet-config")
    g.add_argument("--out-dir", dest="out_dir", default=None)

    a = sub.add_parser("assemble-ledger")
    a.add_argument("--repo", default="ferraroroberto/fleet-config")
    a.add_argument("--horizon-file", dest="horizon_file")
    a.add_argument("--discoveries-file", dest="discoveries_file")
    a.add_argument("--out", required=True)

    args = ap.parse_args(argv)
    if args.cmd == "gather":
        return cmd_gather(args)
    if args.cmd == "assemble-ledger":
        return cmd_assemble_ledger(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
