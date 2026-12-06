"""Unit tests for skills/_lib/parity/check.py, with `gh` replaced: no network, no process.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/repo/test_parity.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from parity import check as pc  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402

_h = CheckHarness()
check = _h.check

OWN = ("o/app", 5)
SIB = ("o/app-lite", 9)
pc.OWNER = "o"


def fake(body="", comments=(), labels=(), states=None, timeline=(), search=()):
    """A `gh` that answers from the given facts; a ref missing from `states` is unreadable,
    and `timeline=None` / `search=None` make that lookup unreadable."""

    def gh(args):
        if args[0] in ("api", "search"):
            rows = timeline if args[0] == "api" else search
            if rows is None:
                raise pc.GhError("HTTP 502")
            return "\n".join(json.dumps(r) for r in rows)
        ref = (args[args.index("--repo") + 1], int(args[2]))
        if ref == OWN:
            return json.dumps({"body": body, "comments": [{"body": c} for c in comments],
                               "labels": [{"name": n} for n in labels]})
        if ref not in (states or {}):
            raise pc.GhError("could not resolve to an Issue")
        state = states[ref]
        kind = "pull" if state == "PR" else "issues"
        return json.dumps({"state": "MERGED" if state == "PR" else state,
                           "url": f"https://github.com/{ref[0]}/{kind}/{ref[1]}"})

    return gh


def run(**facts):
    pc._gh = fake(**facts)
    return pc.check(OWN)


def row(body, repo="o/app-lite", number=9):
    return {"repo": repo, "number": number, "body": body}


# ---- which lines name a counterpart ----

for text in ("Lite counterpart: o/app-lite#9", "Counterpart of app-lite#9.",
             "Parity with https://github.com/o/app-lite/issues/9 (fixed there)."):
    check(pc.counterpart_refs([text], "o/app") == [SIB], f"{text!r} names the sibling")
for text in ("Follow-up to o/app-lite#9", "Counterpart of #9 and app#9", "Parity: the same sheet exists in app-lite.",
             "Parity port in https://github.com/o/app-lite/pull/9", "Counterpart shipped in PR#9"):
    check(pc.counterpart_refs([text], "o/app") == [], f"{text!r} names no sibling issue")

# ---- the verdict ----

check(run(body="Just a bug. See o/other#1.") == "PARITY=none", "no counterpart is none")
check(run(body="Lite counterpart: o/app-lite#9", states={SIB: "OPEN"}) == "PARITY=open o/app-lite#9",
      "an open sibling is named")
check(run(comments=["Counterpart: o/app-lite#9"], states={SIB: "CLOSED"}) == "PARITY=done",
      "a closed sibling linked only in a comment is done")
for source in ("timeline", "search"):
    got = run(states={SIB: "OPEN"}, **{source: [row("Counterpart of app#5.")]})
    check(got == "PARITY=open o/app-lite#9", f"a sibling that alone carries the link is found by {source}, got {got!r}")
check(run(search=[row("Seen while working o/app#5.")]) == "PARITY=none",
      "a cross-reference without counterpart wording is not a counterpart")
check(run(body="Counterpart: o/app-lite#9", states={SIB: "PR"}) == "PARITY=none", "a pull request is no sibling issue")

got = run(body="Counterpart: o/app-lite#9")
check(got.startswith("PARITY=unknown") and "o/app-lite#9" in got, f"an unreadable sibling is unknown, got {got!r}")
got = run(body="Counterpart: o/app-lite#9 and parity: o/third#2", states={("o/third", 2): "CLOSED"})
check(got.startswith("PARITY=unknown"), f"one closed and one unreadable is never done, got {got!r}")
got = run(body="Counterpart: o/app-lite#9 and o/third#2", states={SIB: "OPEN"})
check(got.startswith("PARITY=open o/app-lite#9 ") and "o/third#2" in got, f"open keeps the unread ref, got {got!r}")
for source in ("timeline", "search"):
    got = run(**{source: None})
    check(got.startswith("PARITY=unknown"), f"an unreadable {source} is unknown, never none, got {got!r}")
got = run(body="Counterpart: o/app-lite#9", states={SIB: "CLOSED"}, search=None)
check(got.startswith("PARITY=unknown"), f"a closed sibling with an unread search is never done, got {got!r}")
got = run(labels=["parity"])
check(got.startswith("PARITY=unknown"), f"a parity label with no link is unknown, got {got!r}")

pc._gh = lambda args: (_ for _ in ()).throw(pc.GhError("HTTP 404"))
got = pc.check(OWN)
check(got.startswith("PARITY=unknown"), f"an unreadable issue is unknown, got {got!r}")
check(pc.main(["o/app#5"]) == 3, "unknown exits 3")
pc._gh = fake()
check(pc.main(["app#5"]) == 0, "a bare repo name takes the fleet owner, and none exits 0")

_h.report_and_exit("test_parity")
