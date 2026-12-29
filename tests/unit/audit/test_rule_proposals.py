"""Tests for skills/_lib/rule_proposals: what the audits file instead of cleanup issues.

A fake `gh` records every call, so "wrote nothing" and "filed once" are observed, not assumed.

Run with the repo venv: `tests/unit/audit/test_rule_proposals.py` (also invoked by tests/run_acceptance.py)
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
from rule_proposals import cli, core  # noqa: E402

_h = CheckHarness()
check = _h.check


def entry(name: str, *evidence: tuple[str, str], **extra) -> dict:
    return {"name": name, "verdict": "check", "enforcer": "comment ratchet", "matches": "the words 'used to'",
            "false_positives": "'a key used to sign'", "evidence": [{"repo": r, "at": a} for r, a in evidence], **extra}


class FakeGh:
    def __init__(self, issues: dict[str, list] | None = None, unreadable: tuple = ()):
        self.issues, self.unreadable, self.created, self.writes = issues or {}, unreadable, [], []

    def __call__(self, args: list[str]) -> str:
        repo = args[args.index("--repo") + 1].split("/")[1]
        if args[:2] == ["issue", "list"]:
            if repo in self.unreadable:
                raise SystemExit("gh failed")
            return json.dumps(self.issues.get(repo, []))
        self.writes.append(args[:2])
        if args[:2] == ["issue", "create"]:
            self.created.append((repo, args[args.index("--title") + 1], args[args.index("--body") + 1]))
            return f"https://github.com/ferraroroberto/{repo}/issues/{len(self.created)}"
        return ""


# ---- merge and validation ----------------------------------------------------

merged, invalid = core.merge([
    entry("Old History", ("alpha", "a.py:1")),
    {"name": "old-history", "verdict": "taste", "reason": "judgment", "evidence": [{"repo": "beta", "at": "b.py:2"}]},
    entry("wide", ("alpha", "x:1"), ("alpha", "x:2"), ("alpha", "x:3")),
    {"name": "u", "verdict": "undecided", "evidence": [{"repo": "alpha", "at": "x"}]},
    dict(entry("bare", ("alpha", "x")), matches=" "),
    entry("empty"),
])
check([(p["name"], p["verdict"], len(p["evidence"])) for p in merged] == [("wide", "check", 3), ("old-history", "check", 2)],
      f"merge: one proposal per name, a check beats taste, evidence unioned, most evidenced first (got {merged})")
check(len(invalid) == 3 and "undecided" in invalid[0] and "missing matches" in invalid[1] and "no evidence" in invalid[2],
      f"merge: an undecided, incomplete or unevidenced entry is rejected with its reason, never filed (got {invalid})")

# ---- routing and public safety ----------------------------------------------

two, one = merged[1], merged[0]
check(core.target_repo(two) == "project-scaffolding" and core.target_repo(one) == "alpha",
      "evidence in several repos goes to the scaffold, one repo to its owner")
check("a.py:1" not in core.render_body(two, "project-scaffolding") and "alpha: 1, beta: 1" in core.render_body(two, "project-scaffolding"),
      "an issue on another repo carries counts only, never an audited repo's paths")
check("- `x:1`" in core.render_body(one, "alpha"), "the owning repo's issue cites the evidence")

# ---- filing: dedupe, closed stays closed, cap, dry run, unknown --------------

gh = FakeGh()
rows = core.file_proposals(merged, gh, dry_run=False)
check([r["outcome"] for r in rows] == ["created", "created"] and [c[:2] for c in gh.created]
      == [("alpha", "rule-proposal: wide"), ("project-scaffolding", "rule-proposal: old-history")],
      f"a new check proposal is filed once in its target repo (got {gh.created})")
check(core.marker("wide") in gh.created[0][2], "the filed body carries the identity marker")

# A later run: the first is still open, the second was declined (closed). Neither is filed again,
# even though the open one was filed on a single repo and its evidence has since spread to two.
later = FakeGh({"alpha": [{"number": 1, "state": "OPEN", "body": core.marker("wide"), "url": "u1"}],
                "project-scaffolding": [{"number": 2, "state": "CLOSED", "body": core.marker("old-history"), "url": "u2"}]})
spread = [dict(one, evidence=one["evidence"] + [("beta", "y:1")]), two]
rows = core.file_proposals(spread, later, dry_run=False)
check([(r["outcome"], r["url"]) for r in rows] == [("exists", "u1"), ("closed", "u2")] and later.writes == [],
      f"an open proposal is left alone and a closed one never returns (got {[r['outcome'] for r in rows]}, {later.writes})")

many, _ = core.merge([entry(f"rule-{n}", ("alpha", f"f:{n}")) for n in range(5)])
gh = FakeGh()
rows = core.file_proposals(many, gh, dry_run=False)
check(len(gh.created) == core.MAX_NEW == 3 and [r["outcome"] for r in rows].count("deferred") == 2,
      f"a run files at most three new issues and names the rest deferred (filed {len(gh.created)})")

gh = FakeGh()
rows = core.file_proposals(many, gh, dry_run=True)
check(gh.writes == [] and [r["outcome"] for r in rows].count("would-create") == 3,
      f"a dry run reads, yields proposals and writes nothing (writes {gh.writes})")

gh = FakeGh(unreadable=("alpha",))
rows = core.file_proposals(many[:1], gh, dry_run=False)
check(rows[0]["outcome"] == "unknown" and gh.writes == [], "an unreadable proposal list files nothing, never a duplicate")

# ---- the CLI: digest section, exit codes -------------------------------------

with tempfile.TemporaryDirectory() as tmp:
    good = Path(tmp, "alpha.json")
    good.write_text(json.dumps({"proposals": [entry("wide", ("alpha", "secret/path.py:1")),
                                              {"name": "t", "verdict": "taste", "reason": "needs judgment",
                                               "evidence": [{"repo": "alpha", "at": "z"}]}]}), encoding="utf-8")
    out_md = Path(tmp, "digest.md")
    gh = FakeGh()
    with contextlib.redirect_stdout(io.StringIO()) as printed:
        code = cli.cmd_file([good], True, core.MAX_NEW, out_md, gh)
    section = out_md.read_text(encoding="utf-8")
    check(code == 0 and gh.writes == [] and "RULE_PROPOSALS=created=0|would-create=1|" in printed.getvalue(),
          f"cli dry run: exit 0, one would-create, nothing written (got {code}, {printed.getvalue()!r})")
    check("Taste, dropped:" in section and "needs judgment" in section and "secret/path.py" not in section,
          f"the digest section lists proposals and taste drops by repo and count, no paths (got {section!r})")
    bad = Path(tmp, "bad.json")
    bad.write_text("{not json", encoding="utf-8")
    gh = FakeGh()
    with contextlib.redirect_stderr(io.StringIO()):
        check(cli.cmd_file([good, bad], False, core.MAX_NEW, None, gh) == 2 and gh.writes == [],
              "cli: an unreadable proposal file files nothing at all")
    with contextlib.redirect_stdout(io.StringIO()) as printed:
        code = cli.cmd_known(["alpha"], gh=FakeGh(unreadable=("alpha",)))
    check(code == 1 and "KNOWN=unknown|repo=alpha" in printed.getvalue(), "cli known: an unreadable repo is unknown, not empty")

_h.report_and_exit("test_rule_proposals")
