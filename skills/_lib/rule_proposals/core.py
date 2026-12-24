"""Merge an audit run's rule proposals, and file the few that are new.

A model-judged audit finds something new every time it is asked, so its findings never
become cleanup work. For each kind of finding it proposes a deterministic check, or calls
it taste and drops it. This module owns the exact half:

- **Merge** by rule name across proposal files (one per audited repo). Any `check` beats
  `taste` for the same name; evidence is unioned.
- **Route.** Evidence in more than one repo goes to project-scaffolding, else to the owning repo.
- **Dedupe for good.** Identity is a hidden `<!-- rule-proposal: name=<slug> -->` marker.
  An open match is left alone and a closed one is never filed again, so a rule the owner
  declined or already shipped does not come back with the next run.
- **Cap** the new issues of one run; the rest are named as deferred.
- **Unknown is not new.** A repo whose proposals cannot be listed gets nothing filed.

An issue on a repo other than the one holding the evidence carries counts only, never paths:
the scaffold is public and the audited repo may not be. A `security` proposal names no repo either.

`classes.py` decides which of the codebase audit's findings reach this module.
"""

from __future__ import annotations

import json
import re
from typing import Callable, Optional

from structural.promotion import OWNER
from structural.scope import slugify

SCAFFOLD = "project-scaffolding"
LABEL = "rule-proposal"
TYPE_LABEL = "enhancement"
LABEL_DESC = "A deterministic check proposed by an audit; the owner decides"
# New issues one run may open, so a run proposes "at most a few".
MAX_NEW = 3
# Evidence lines quoted in an owning repo's issue; the count above them is always complete.
MAX_EVIDENCE_LINES = 15
# Every proposal issue of a repo, open and closed, fits well inside this.
LIST_LIMIT = 200
VERDICTS = ("check", "taste")
CHECK_FIELDS = ("enforcer", "matches", "false_positives")

_MARKER_RE = re.compile(r"^[ \t]*<!--[ \t]*rule-proposal:[ \t]*name=([a-z0-9-]+)[ \t]*-->[ \t]*$", re.M)
_REPO_RE = re.compile(r"^[\w.-]+$")

Gh = Callable[[list[str]], str]


def marker(slug: str) -> str:
    return f"<!-- rule-proposal: name={slug} -->"


def _bare(repo: str) -> str:
    return repo.split("/")[-1]


def validate(entry: object) -> tuple[Optional[dict], Optional[str]]:
    """`(proposal, None)` when the entry is complete, else `(None, why)`."""
    if not isinstance(entry, dict):
        return None, "entry is not an object"
    slug = slugify(str(entry.get("name") or ""))
    if not slug:
        return None, "no kebab-case name"
    verdict = entry.get("verdict")
    if verdict not in VERDICTS:
        return None, f"{slug}: verdict is {verdict!r}, not check or taste"
    required = CHECK_FIELDS if verdict == "check" else ("reason",)
    missing = [f for f in required if not str(entry.get(f) or "").strip()]
    if missing:
        return None, f"{slug}: missing {', '.join(missing)}"
    evidence: list[tuple[str, str]] = []
    raw = entry.get("evidence")
    for item in raw if isinstance(raw, list) else []:
        repo = _bare(str(item.get("repo") or "")) if isinstance(item, dict) else ""
        at = str(item.get("at") or "").strip() if isinstance(item, dict) else ""
        if not _REPO_RE.match(repo) or not at:
            return None, f"{slug}: evidence needs repo and at (path:line)"
        evidence.append((repo, at))
    if not evidence:
        return None, f"{slug}: no evidence"
    owner_repo = _bare(str(entry.get("owner_repo") or ""))
    if owner_repo and not _REPO_RE.match(owner_repo):
        return None, f"{slug}: owner_repo is not a repository name"
    text = {f: " ".join(str(entry.get(f) or "").split()) for f in (*CHECK_FIELDS, "reason", "kind")}
    return {"name": slug, "verdict": verdict, "owner_repo": owner_repo, "evidence": evidence, **text}, None


def merge(entries: list[object]) -> tuple[list[dict], list[str]]:
    """One proposal per name, most evidenced first, plus why each rejected entry was rejected."""
    by_name: dict[str, dict] = {}
    invalid: list[str] = []
    for entry in entries:
        proposal, why = validate(entry)
        if proposal is None:
            invalid.append(why or "invalid entry")
            continue
        held = by_name.get(proposal["name"])
        if held is None:
            by_name[proposal["name"]] = proposal
            continue
        evidence = held["evidence"] + [e for e in proposal["evidence"] if e not in held["evidence"]]
        if proposal["verdict"] == "check" and held["verdict"] != "check":
            held = proposal
        by_name[proposal["name"]] = {**held, "evidence": evidence}
    return sorted(by_name.values(), key=lambda p: (-len(p["evidence"]), p["name"])), invalid


def repo_counts(proposal: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for repo, _at in proposal["evidence"]:
        counts[repo] = counts.get(repo, 0) + 1
    return dict(sorted(counts.items()))


def seen_text(proposal: dict) -> str:
    """Where a proposal was seen, safe to publish: a security one is a bare count, naming no repo."""
    counts = repo_counts(proposal)
    if proposal["kind"] == "security":
        return f"{sum(counts.values())} in {len(counts)} repo(s)"
    return ", ".join(f"{repo}: {n}" for repo, n in counts.items())


def target_repo(proposal: dict) -> str:
    repos = list(repo_counts(proposal))
    if len(repos) > 1:
        return SCAFFOLD
    return proposal["owner_repo"] or repos[0]


def render_body(proposal: dict, target: str) -> str:
    counts = repo_counts(proposal)
    lines = [
        marker(proposal["name"]),
        "An audit proposes this deterministic check. Nothing is fixed until it is accepted. Close this issue "
        "as completed when the check ships, or as not planned to decline it; it is not proposed again.",
        "",
        f"**Where it would live:** {proposal['enforcer']}",
        f"**What it matches:** {proposal['matches']}",
        f"**Expected false positives:** {proposal['false_positives']}",
    ]
    if proposal["kind"]:
        lines.append(f"**Kind of finding:** {proposal['kind']}")
    lines += ["", "## Seen", "", seen_text(proposal)]
    if list(counts) == [target] and proposal["kind"] != "security":
        shown = proposal["evidence"][:MAX_EVIDENCE_LINES]
        lines += ["", *[f"- `{at}`" for _repo, at in shown]]
        if len(proposal["evidence"]) > len(shown):
            lines.append(f"- and {len(proposal['evidence']) - len(shown)} more")
    return "\n".join(lines) + "\n"


def list_known(repo: str, gh: Gh) -> dict[str, dict]:
    """`{name: {"state": "OPEN"|"CLOSED", "reason": ..., "url": ...}}` for a repo's proposals; open beats closed."""
    out = gh(["issue", "list", "--repo", f"{OWNER}/{repo}", "--label", LABEL, "--state", "all",
              "--limit", str(LIST_LIMIT), "--json", "number,state,stateReason,body,url"])
    known: dict[str, dict] = {}
    for issue in sorted(json.loads(out or "[]"), key=lambda i: i["number"]):
        found = _MARKER_RE.search(issue.get("body") or "")
        if not found:
            continue
        row = {"state": str(issue.get("state", "")).upper(), "url": issue.get("url", ""),
               "reason": str(issue.get("stateReason") or "").upper()}
        if found[1] not in known or row["state"] == "OPEN":
            known[found[1]] = row
    return known


def _create(proposal: dict, target: str, gh: Gh) -> str:
    repo = f"{OWNER}/{target}"
    try:
        gh(["label", "create", LABEL, "--repo", repo, "--description", LABEL_DESC])
    except SystemExit:
        pass  # the label already exists; a real failure surfaces on the create below
    return gh(["issue", "create", "--repo", repo, "--title", f"rule-proposal: {proposal['name']}",
               "--body", render_body(proposal, target), "--label", TYPE_LABEL, "--label", LABEL,
               "--assignee", "@me"])


def file_proposals(proposals: list[dict], gh: Gh, dry_run: bool, max_new: int = MAX_NEW) -> list[dict]:
    """Each proposal with its `outcome` (and `url`, `target`); only `created` wrote anything."""
    listed: dict[str, Optional[dict[str, dict]]] = {}

    def known_in(repo: str) -> Optional[dict[str, dict]]:
        if repo not in listed:
            try:
                listed[repo] = list_known(repo, gh)
            except (SystemExit, ValueError, KeyError, TypeError):
                listed[repo] = None
        return listed[repo]

    new = 0
    out: list[dict] = []
    for proposal in proposals:
        if proposal["verdict"] == "taste":
            out.append({**proposal, "outcome": "taste"})
            continue
        target = target_repo(proposal)
        # Every place an earlier run could have filed this name: the evidence can grow from one repo to many.
        places = dict.fromkeys((target, SCAFFOLD, *repo_counts(proposal)))
        reads = [known_in(repo) for repo in places]
        matches = [r[proposal["name"]] for r in reads if r is not None and proposal["name"] in r]
        row = {**proposal, "target": target}
        if matches:
            match = next((m for m in matches if m["state"] == "OPEN"), matches[0])
            row.update(outcome="exists" if match["state"] == "OPEN" else "closed", url=match["url"])
        elif any(r is None for r in reads):
            row.update(outcome="unknown")
        elif new >= max_new:
            row.update(outcome="deferred")
        elif dry_run:
            new += 1
            row.update(outcome="would-create", body=render_body(proposal, target))
        else:
            try:
                row.update(outcome="created", url=_create(proposal, target, gh))
                new += 1
            except SystemExit:
                row.update(outcome="unknown")
        out.append(row)
    return out


_OUTCOMES = {
    "created": "filed {url}",
    "would-create": "would file on {target}",
    "exists": "already proposed {url}",
    "closed": "declined or shipped {url}",
    "deferred": "not filed, over this run's cap",
    "watched": "watched: seen once, promoted if it comes back",
    "unknown": "not filed: existing proposals could not be read or the issue could not be created",
}


def outcome_text(row: dict) -> str:
    return _OUTCOMES[row["outcome"]].format(url=row.get("url", ""), target=row.get("target", ""))


def digest_lines(rows: list[dict], invalid: list[str]) -> list[str]:
    """The digest's rule-proposal section. Repo names and counts only, so it is safe to post."""
    checks = [r for r in rows if r["verdict"] == "check"]
    taste = [r for r in rows if r["verdict"] == "taste"]
    lines = ["Rule proposals:"]
    lines += [f"- {r['name']} ({r['enforcer']}; seen: {seen_text(r)}): {outcome_text(r)}" for r in checks]
    if not checks:
        lines.append("- none")
    if taste:
        lines += ["", "Taste, dropped:"]
        lines += [f"- {r['name']}: {r['reason']} (seen: {seen_text(r)})" for r in taste]
    if invalid:
        lines += ["", "Not proposed, incomplete:"]
        lines += [f"- {why}" for why in invalid]
    return lines


def summary_line(rows: list[dict], invalid: list[str]) -> str:
    counts = {k: sum(r["outcome"] == k for r in rows) for k in (*_OUTCOMES, "taste") if k != "watched"}
    parts = "|".join(f"{k}={v}" for k, v in counts.items())
    return f"RULE_PROPOSALS={parts}|invalid={len(invalid)}"
