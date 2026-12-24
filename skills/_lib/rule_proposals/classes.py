"""The codebase audit's findings by class: what is promoted to a rule, what is filed, and the trend.

The audit reads for `security` and `bug` only; an entry of any other kind is rejected here, so the
scope does not rest on the prompt. A finding *class* is a proposal name, stable across runs:

- **`check`** (a script could catch it). Seen in two or more repos, or in an earlier run, it is
  promoted: one `rule-proposal` issue in project-scaffolding (`core.file_proposals` dedupes and caps).
  Seen once, it is only watched, and its reading makes the next sighting a promotion.
- **`one-off`** (no rule can catch it). A bug goes into the repo's single managed bug issue, so a run
  opens at most one issue per repo. A security one is healed by the audit itself and files nothing here.

Readings live in the digest-state issue as `class:<name>:` lines, next to `class-runs:` (repos audited
per run, since a count of zero means little when few repos were read). An unreadable state is
`unknown`: nothing is promoted on history alone and no state is handed back to overwrite it with.

Security is public only as rule ids and counts: no repo name, path, reason or finding text.
"""

from __future__ import annotations

import re
from typing import Optional, Protocol

from structural.promotion import OWNER

from rule_proposals import core

KINDS = ("security", "bug")
VERDICTS = ("check", "one-off")
STATE_REPO = f"{OWNER}/fleet-config"
SECURITY_ENFORCER = "security ratchet: a rule in `scripts/ratchets/security_rules/<category>.yaml`"
BUG_TITLE = "audit: bug findings"
BUG_FIELDS = ("what", "fix", "quote")
# A year of monthly readings.
KEEP_READINGS = 12

_CLASS_RE = re.compile(r"^class:([a-z0-9-]+):\s*kind=(security|bug)\b(.*)$", re.M)
_RUNS_RE = re.compile(r"^class-runs:(.*)$", re.M)
_READING_RE = re.compile(r"(\d{4}-\d{2}-\d{2})=(\d+)/(\d+)")
_RUN_RE = re.compile(r"(\d{4}-\d{2}-\d{2})=(\d+)(?!/)")


class Issues(Protocol):
    """The two `audit_issue` functions used here, so a test can swap them."""

    def get_managed(self, repo: str, kind: str) -> dict: ...

    def upsert_issue(self, repo: str, kind: str, title: str, body: str, label: Optional[str]) -> str: ...


def parse_state(body: str) -> dict:
    """`{"runs": {date: audited}, "classes": {name: {"kind", "readings": {date: (count, repos)}}}}`."""
    body = body.replace("\r\n", "\n")
    runs = _RUNS_RE.search(body)
    return {
        "runs": {d: int(n) for d, n in _RUN_RE.findall(runs[1])} if runs else {},
        "classes": {name: {"kind": kind, "readings": {d: (int(c), int(r)) for d, c, r in _READING_RE.findall(rest)}}
                    for name, kind, rest in _CLASS_RE.findall(body)},
    }


def state_lines(state: dict) -> list[str]:
    kept = sorted(state["runs"])[-KEEP_READINGS:]
    lines = ["class-runs: " + " ".join(f"{d}={state['runs'][d]}" for d in kept)] if kept else []
    for name, row in sorted(state["classes"].items()):
        readings = {d: v for d, v in sorted(row["readings"].items()) if d in kept}
        if any(count for count, _ in readings.values()):
            lines.append(f"class:{name}: kind={row['kind']} " + " ".join(f"{d}={c}/{r}" for d, (c, r) in readings.items()))
    return lines


def collect(entries: list[object]) -> tuple[list[dict], dict[str, list[dict]], list[str]]:
    """`(classes, one-off bugs by repo, why each rejected entry was rejected)`."""
    accepted: list[object] = []
    invalid: list[str] = []
    security: set[str] = set()
    for entry in entries:
        name = core.slugify(str(entry.get("name") or "")) if isinstance(entry, dict) else ""
        if not isinstance(entry, dict) or not name:
            invalid.append("entry without a kebab-case name")
            continue
        if entry.get("kind") not in KINDS:
            invalid.append(f"{name}: kind is not security or bug, so it is out of the audit's scope")
            continue
        if entry.get("verdict") not in VERDICTS:
            invalid.append(f"{name}: verdict is not check or one-off")
            continue
        if entry["kind"] == "security":
            security.add(name)
        elif entry["verdict"] == "one-off" and not _bugs_complete(entry):
            invalid.append(f"{name}: a one-off bug needs {', '.join(BUG_FIELDS)} on every evidence item")
            continue
        accepted.append(entry)
    shaped = []
    for entry in accepted:
        # One sighting as security makes the whole class security: the stricter publication rule wins.
        kind = "security" if core.slugify(str(entry["name"])) in security else "bug"
        shaped.append({**entry, "kind": kind, "owner_repo": core.SCAFFOLD,
                       "verdict": "check" if entry["verdict"] == "check" else "taste",
                       **({"enforcer": SECURITY_ENFORCER} if kind == "security" else {})})
    classes, incomplete = core.merge(shaped)
    one_off = {c["name"] for c in classes if c["verdict"] == "taste" and c["kind"] == "bug"}
    bugs: dict[str, list[dict]] = {}
    for entry in accepted:
        if core.slugify(str(entry["name"])) in one_off:
            for item in entry.get("evidence") or []:
                if isinstance(item, dict) and item.get("repo") and item.get("at"):
                    bugs.setdefault(str(item["repo"]).split("/")[-1], []).append(item)
    return classes, bugs, invalid + incomplete


def _bugs_complete(entry: dict) -> bool:
    evidence = entry.get("evidence")
    return isinstance(evidence, list) and all(
        isinstance(i, dict) and all(str(i.get(f) or "").strip() for f in BUG_FIELDS) for i in evidence)


def promotable(proposal: dict, state: Optional[dict], today: str) -> bool:
    """A checkable class seen in two or more repos now, or in an earlier run."""
    if proposal["verdict"] != "check":
        return False
    if len(core.repo_counts(proposal)) > 1:
        return True
    readings = (state or {"classes": {}})["classes"].get(proposal["name"], {}).get("readings", {})
    return any(count and day < today for day, (count, _repos) in readings.items())


def advance(state: dict, classes: list[dict], audited: int, today: str) -> dict:
    """`state` with this run's reading added, zero for a known class nobody saw. No repo audited adds nothing."""
    if not audited:
        return state
    seen = {c["name"]: (c["kind"], len(c["evidence"]), len(core.repo_counts(c))) for c in classes}
    out: dict = {"runs": {**state["runs"], today: state["runs"].get(today, 0) + audited}, "classes": {}}
    for name in {*state["classes"], *seen}:
        held = state["classes"].get(name, {"kind": "bug", "readings": {}})
        kind, count, repos = seen.get(name, (held["kind"], 0, 0))
        # A second run on one day reads the repos the first left, so the two add up.
        before = held["readings"].get(today, (0, 0))
        out["classes"][name] = {
            "kind": "security" if "security" in (kind, held["kind"]) else "bug",
            "readings": {**held["readings"], today: (before[0] + count, before[1] + repos)}}
    return out


def _bug_line(item: dict) -> str:
    what, fix, quote = (" ".join(str(item[f]).replace("`", "'").split()) for f in BUG_FIELDS)
    return f"- [ ] **{str(item['at']).strip()}** — {what} Fix: {fix} Quote: `{quote}`."


def _already_listed(body: str, item: dict) -> bool:
    path = str(item["at"]).strip().split(":")[0]
    quote = " ".join(str(item["quote"]).replace("`", "'").split())
    return any(f"**{path}:" in line and f"`{quote}`" in line for line in body.splitlines())


def file_bugs(bugs: dict[str, list[dict]], issues: Issues, dry_run: bool) -> list[dict]:
    """One row per repo with one-off bugs; each repo has one managed issue, extended while it is open."""
    rows: list[dict] = []
    for repo, items in sorted(bugs.items()):
        target = f"{OWNER}/{repo}"
        try:
            held = issues.get_managed(target, "bug")
            body = held["body"] or "Bugs the codebase audit found that no deterministic rule could catch.\n"
            new = [i for i in items if not _already_listed(body, i)]
            if not new:
                rows.append({"repo": repo, "outcome": "already listed", "count": 0})
                continue
            if dry_run:
                rows.append({"repo": repo, "outcome": "would file", "count": len(new)})
                continue
            merged = body.rstrip("\n") + "\n" + ("" if held["body"] else "\n") + "\n".join(map(_bug_line, new)) + "\n"
            url = issues.upsert_issue(target, "bug", BUG_TITLE, merged, "bug")
            rows.append({"repo": repo, "outcome": "extended" if held["number"] else "filed", "count": len(new), "url": url})
        except (SystemExit, ValueError, KeyError, TypeError):
            rows.append({"repo": repo, "outcome": "unknown", "count": len(items)})
    return rows


def adopted_rules(gh: core.Gh) -> Optional[dict[str, str]]:
    """`{name: url}` of the scaffold's proposals closed as completed, or None when they cannot be read."""
    try:
        known = core.list_known(core.SCAFFOLD, gh)
    except (SystemExit, ValueError, KeyError, TypeError):
        return None
    return {name: row["url"] for name, row in known.items() if row["state"] == "CLOSED" and row["reason"] == "COMPLETED"}


def _trend(name: str, state: Optional[dict]) -> str:
    if state is None:
        return "trend unknown"
    readings = state["classes"].get(name, {}).get("readings", {})
    return "trend " + " → ".join(f"{day}: {count}" for day, (count, _repos) in sorted(readings.items()))


def _status(name: str, rows: dict[str, dict], adopted: Optional[dict[str, str]]) -> str:
    if adopted and name in adopted:
        return f"rule adopted {adopted[name]}"
    row = rows.get(name)
    if row is None:
        return "not seen this run"
    return "no rule can catch it" if row["outcome"] == "one-off" else core.outcome_text(row)


def digest_lines(rows: list[dict], bug_rows: list[dict], invalid: list[str], state: Optional[dict],
                 adopted: Optional[dict[str, str]], audited: int) -> list[str]:
    """The digest section. Security classes carry a rule id and counts only."""
    by_name = {r["name"]: r for r in rows}
    names = sorted({*by_name, *(state["classes"] if state else {})})
    lines = [f"Findings by class ({audited} repos audited):"]
    for name in names:
        row = by_name.get(name)
        kind = row["kind"] if row else state["classes"][name]["kind"]
        lines.append(f"- {name} ({kind}): {core.seen_text(row) if row else '0'}; {_trend(name, state)}; "
                     f"{_status(name, by_name, adopted)}")
    if not names:
        lines.append("- none")
    if state is None:
        lines.append("- history unknown (the digest state could not be read): no trend, and no promotion on history alone")
    promoted = [r for r in rows if r["outcome"] in ("created", "would-create")]
    lines += ["", "Promotions proposed:", *([f"- {r['name']}: {core.outcome_text(r)}" for r in promoted] or ["- none"])]
    lines += ["", "Rules adopted for a class the audit has seen:"]
    if adopted is None:
        lines.append("- unknown (project-scaffolding's proposals could not be read)")
    else:
        lines += [f"- {n}: {adopted[n]}; {_trend(n, state)}" for n in names if n in adopted] or ["- none"]
    lines += ["", "Bug issues, one per repo:"]
    lines += [f"- {r['repo']}: {r['outcome']}, {r['count']} new {r.get('url', '')}".rstrip() for r in bug_rows] or ["- none"]
    if invalid:
        lines += ["", "Rejected entries:", *[f"- {why}" for why in invalid]]
    return lines


def load_state(issues: Issues) -> Optional[dict]:
    try:
        return parse_state(issues.get_managed(STATE_REPO, "digest")["body"])
    except (SystemExit, ValueError, KeyError, TypeError):
        return None


def run(entries: list[object], audited: int, today: str, gh: core.Gh, issues: Issues, dry_run: bool) -> dict:
    """File one audit run. `state_lines` is None when the previous state was unreadable."""
    classes, bugs, invalid = collect(entries)
    audited = max(audited, len({repo for c in classes for repo in core.repo_counts(c)}))
    state = load_state(issues)
    promote = [c for c in classes if promotable(c, state, today)]
    filed = {r["name"]: r for r in core.file_proposals(promote, gh, dry_run)}
    rows = [filed.get(c["name"]) or {**c, "outcome": "watched" if c["verdict"] == "check" else "one-off"} for c in classes]
    bug_rows = file_bugs(bugs, issues, dry_run)
    after = advance(state, classes, audited, today) if state is not None else None
    adopted = adopted_rules(gh)
    failed = bool(invalid) or state is None or adopted is None or any(r["outcome"] == "unknown" for r in [*rows, *bug_rows])
    counts = {k: sum(r["outcome"] == k for r in rows) for k in ("created", "would-create", "watched", "one-off", "unknown")}
    return {
        "digest": digest_lines(rows, bug_rows, invalid, after, adopted, audited),
        "state_lines": state_lines(after) if after is not None else None,
        "bodies": [(r["name"], r["body"]) for r in rows if r["outcome"] == "would-create"],
        "summary": "AUDIT_CLASSES=" + "|".join(f"{k}={v}" for k, v in counts.items())
                   + f"|bug-issues={sum(r['outcome'] in ('filed', 'extended') for r in bug_rows)}|invalid={len(invalid)}"
                   + f"|state={'unknown' if after is None else 'ok'}",
        "failed": failed,
    }
