"""Tests for skills/_lib/rule_proposals/classes.py: what the codebase audit promotes, files and counts.

A fake `gh` and a fake managed-issue store record every write, so "one proposal, no per-repo issue"
and "at most one bug issue per repo" are observed. The security cases assert on everything published.

Run with the repo venv: `tests/unit/audit/test_audit_classes.py` (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from rule_proposals import classes, cli, core  # noqa: E402

_h = CheckHarness()
check = _h.check
TODAY = "2027-01-07"


class Gh:
    """`gh issue list|create` and `gh label create`; `closed` maps a proposal name to its stateReason."""

    def __init__(self, closed: dict[str, str] | None = None, down: bool = False):
        self.closed, self.down, self.created = closed or {}, down, []

    def __call__(self, args: list[str]) -> str:
        repo = args[args.index("--repo") + 1].split("/")[1]
        if args[:2] == ["issue", "list"]:
            if self.down:
                raise SystemExit("gh failed")
            return json.dumps([{"number": n, "state": "CLOSED", "stateReason": why, "body": core.marker(name), "url": f"u-{name}"}
                               for n, (name, why) in enumerate(self.closed.items()) if repo == core.SCAFFOLD])
        if args[:2] == ["issue", "create"]:
            self.created.append((repo, args[args.index("--title") + 1], args[args.index("--body") + 1]))
            return "u-new"
        return ""


class Managed:
    """The managed issues of every repo; `None` as the digest body makes the state unreadable."""

    def __init__(self, digest: str | None = "", bugs: dict[str, str] | None = None):
        self.digest, self.bugs, self.writes = digest, bugs or {}, []

    def get_managed(self, repo: str, kind: str) -> dict:
        if kind == "digest":
            if self.digest is None:
                raise SystemExit("gh failed")
            return {"number": 18, "body": self.digest, "duplicates": []}
        body = self.bugs.get(repo.split("/")[1], "")
        return {"number": 7 if body else None, "body": body, "duplicates": []}

    def upsert_issue(self, repo: str, kind: str, title: str, body: str, label: str | None) -> str:
        self.writes.append((repo.split("/")[1], kind, body))
        return "u-bug"


def rule(name: str, *repos: str, kind: str = "bug") -> dict:
    return {"name": name, "kind": kind, "verdict": "check", "enforcer": "conventions ratchet", "matches": "a shape",
            "false_positives": "none", "evidence": [{"repo": r, "at": f"private/{r}.py:1"} for r in repos]}


def one_off(name: str, repo: str, at: str = "src/a.py:4", kind: str = "bug") -> dict:
    return {"name": name, "kind": kind, "verdict": "one-off", "reason": "private reason", "evidence": [
        {"repo": repo, "at": at, "what": "The total skips the last row.", "fix": "Include it.", "quote": "rows[:-1]"}]}


def audit(entries: list, gh: Gh, managed: Managed, audited: int = 3, dry_run: bool = False) -> dict:
    return classes.run(entries, audited, TODAY, gh, managed, dry_run)


# ---- scope: security and bug only ---------------------------------------------

gh, managed = Gh(), Managed()
out = audit([{**rule("dupes", "alpha", "beta"), "kind": "duplication"}, {**rule("t", "alpha"), "verdict": "taste"}], gh, managed)
check(gh.created == [] and managed.writes == [] and out["failed"] and "invalid=2" in out["summary"],
      f"scope: another kind or verdict is rejected and files nothing (got {out['summary']})")

# ---- promotion: two repos, or an earlier run ----------------------------------

gh, managed = Gh(), Managed()
out = audit([rule("wide", "alpha"), rule("wide", "beta"), rule("once", "alpha")], gh, managed)
check([c[:2] for c in gh.created] == [("project-scaffolding", "rule-proposal: wide")] and managed.writes == [],
      f"a class in two repos is one scaffold proposal and no repo issue; a single sighting is watched (got {gh.created})")

body = "class-runs: 2026-12-03=5\nclass:once: kind=bug 2026-12-03=1/1\n"
gh = Gh()
audit([rule("once", "alpha")], gh, Managed(body))
check([c[:2] for c in gh.created] == [("project-scaffolding", "rule-proposal: once")],
      f"a class seen in an earlier run is promoted, to the scaffold even with evidence in one repo (got {gh.created})")

for label, digest in (("today", body.replace("2026-12-03", TODAY)), ("an earlier zero", body.replace("=1/1", "=0/0"))):
    gh = Gh()
    audit([rule("once", "alpha")], gh, Managed(digest))
    check(gh.created == [], f"a reading from {label} is not an earlier sighting")

gh = Gh(closed={"wide": "NOT_PLANNED"})
audit([rule("wide", "alpha", "beta")], gh, Managed())
check(gh.created == [], "a declined class is not proposed again")

# ---- security: rule ids and counts, nothing else --------------------------------

gh, managed = Gh(), Managed()
out = audit([rule("open-route", "alpha", "beta", kind="security"), one_off("odd-gap", "gamma", kind="security")], gh, managed)
published = "\n".join([*out["digest"], *out["state_lines"], *(c[2] for c in gh.created)])
check(len(gh.created) == 1 and "security_rules/" in gh.created[0][2] and managed.writes == [],
      f"a repeated security class is one proposal for the security ratchet, a one-off files nothing (got {gh.created}, {managed.writes})")
check(not any(s in published for s in ("alpha", "beta", "gamma", "private", "rows[:-1]", "skips the last")),
      f"security publishes no repo, path, reason or finding text (got {published!r})")
mixed, _, _ = classes.collect([rule("mixed", "alpha"), rule("mixed", "beta", kind="security")])
check(mixed[0]["kind"] == "security", "one security sighting makes the whole class security")

# ---- one-off bugs: one issue per repo -------------------------------------------

two = [one_off("a", "alpha"), one_off("b", "alpha", "src/b.py:9"), one_off("c", "beta")]
gh, managed = Gh(), Managed()
audit(two, gh, managed)
check([(w[0], w[1], w[2].count("- [ ]")) for w in managed.writes] == [("alpha", "bug", 2), ("beta", "bug", 1)] and gh.created == [],
      f"one-off bugs become one issue per repo, holding all of its bugs (got {managed.writes})")
held = Managed(bugs={"alpha": managed.writes[0][2]})
audit([*two, one_off("d", "alpha", "src/d.py:1")], gh, held)
alpha = next(w[2] for w in held.writes if w[0] == "alpha")
check(alpha.count("- [ ]") == 3, f"an open bug issue is extended with the new bug only (got {alpha!r})")
again = Managed(bugs={"alpha": alpha})
audit([one_off("a", "alpha", "src/a.py:40")], gh, again)
check(again.writes == [], "a bug already listed is not added again when its line moved")
no_quote = one_off("a", "alpha")
no_quote["evidence"][0].pop("quote")
managed = Managed()
check("invalid=1" in audit([no_quote], gh, managed)["summary"] and managed.writes == [], "a bug with no quote is never filed")

# ---- dry run and unknown state ---------------------------------------------------

gh, managed = Gh(), Managed()
out = audit([rule("wide", "alpha", "beta"), *two], gh, managed, dry_run=True)
check(gh.created == [] and managed.writes == [] and "would-create=1" in out["summary"], "a dry run writes nothing")

gh = Gh()
out = audit([rule("once", "alpha"), rule("wide", "alpha", "beta")], gh, Managed(None))
check([c[1] for c in gh.created] == ["rule-proposal: wide"] and out["state_lines"] is None and out["failed"]
      and any("history unknown" in line for line in out["digest"]),
      f"an unreadable state promotes on this run alone and returns no state to overwrite it (got {out})")
check(any("unknown (project-scaffolding" in line for line in audit([], Gh(down=True), Managed())["digest"]),
      "unreadable proposals are unknown, never 'no rule adopted'")

# ---- trend across runs -------------------------------------------------------------

body = "class-runs: 2026-11-05=4 2026-12-03=5\nclass:caught: kind=bug 2026-11-05=6/3 2026-12-03=2/1\nclass:gone: kind=bug 2026-12-03=1/1\n"
out = audit([rule("caught", "alpha")], Gh(closed={"caught": "COMPLETED"}), Managed(body))
text = "\n".join(out["digest"])
trend = "trend 2026-11-05: 6 → 2026-12-03: 2 → 2027-01-07: 1"
check(f"- caught: u-caught; {trend}" in text and "- gone (bug): 0; trend 2026-12-03: 1 → 2027-01-07: 0; not seen this run" in text,
      f"the digest shows each class across runs and the adopted rule that catches it (got {text})")
check(out["state_lines"] == ["class-runs: 2026-11-05=4 2026-12-03=5 2027-01-07=3",
                             "class:caught: kind=bug 2026-11-05=6/3 2026-12-03=2/1 2027-01-07=1/1",
                             "class:gone: kind=bug 2026-12-03=1/1 2027-01-07=0/0"], f"the next state (got {out['state_lines']})")
idle = audit([], Gh(), Managed(body), audited=0)["state_lines"]
check(classes.parse_state("\n".join(idle)) == classes.parse_state(body), "a run that audited no repo records no zero")
old = {"runs": {f"2025-{m:02}-01": 1 for m in range(1, 13)}, "classes": {"old": {"kind": "bug", "readings": {"2025-01-01": (3, 1)}}}}
check(not any("old" in line for line in classes.state_lines(classes.advance(old, [], 1, TODAY))),
      "a class unseen in every kept run drops out of the state")

# ---- the CLI ------------------------------------------------------------------------

with tempfile.TemporaryDirectory() as tmp:
    folder, state = Path(tmp), Path(tmp, "state.txt")
    Path(tmp, "alpha.proposals.json").write_text(json.dumps({"proposals": [rule("once", "alpha")]}), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        code = cli.cmd_audit([folder], 1, False, TODAY, None, state, Gh(), Managed())
        check(code == 0 and "class:once:" in state.read_text(encoding="utf-8"), "cli: a folder of proposal files is read and the state written")
        state.unlink()
        code = cli.cmd_audit([folder], 1, False, TODAY, None, state, Gh(), Managed(None))
    check(code == 1 and not state.exists(), "cli: an unreadable state exits 1 and writes no state file")
    Path(tmp, "beta.proposals.json").write_text("{nope", encoding="utf-8")
    gh = Gh()
    with contextlib.redirect_stderr(io.StringIO()):
        check(cli.cmd_audit([folder], 1, False, TODAY, None, None, gh, Managed()) == 2 and gh.created == [],
              "cli: one unreadable proposal file files nothing")
with contextlib.redirect_stdout(io.StringIO()) as printed:
    cli.cmd_known([], True, Gh(), Managed(body))
check("CLASS=caught|kind=bug" in printed.getvalue(), "cli known --classes: names the classes to reuse")

_h.report_and_exit("test_audit_classes")
