"""Unit tests for skills/_lib/parity/lag.py, with `gh` replaced: no network, no process.

The known pairs come from `tests/fixtures/parity_lag/known_pairs.json`, PR rows recorded from the
two public repos (subjects generalised). Run: `tests/unit/repo/parity/test_parity_lag.py` with this repo's .venv
Python (also invoked by tests/run_acceptance.py).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from parity import lag  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402

_h = CheckHarness()
check = _h.check

N, L = lag.NORMAL_REPO, lag.LITE_REPO
SINCE = dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc)
KNOWN = json.loads((REPO / "tests" / "fixtures" / "parity_lag" / "known_pairs.json").read_text(encoding="utf-8"))
NO_OPEN = {N: [], L: []}


def pr(number, title, merged, paths=("src/a.py",), body="", closing=()):
    return {"number": number, "title": title, "mergedAt": merged, "createdAt": merged, "body": body,
            "files": [{"path": p} for p in paths], "closingIssuesReferences": [{"number": c} for c in closing]}


def report(normal, lite, open_issues=NO_OPEN, read_issue=lambda repo, number: ""):
    return lag.build_report(normal, lite, open_issues, SINCE, read_issue)


# ---- the known duplicates pair, with their lag ----

got = report(KNOWN[N], KNOWN[L])
by_normal = {p.normal.number: p for p in got.pairs}
check(sorted(by_normal) == [2925, 3023], f"both known duplicates pair, got {sorted(by_normal)}")
check(by_normal[3023].lite.number == 1092 and by_normal[2925].lite.number == 1034, "each pairs with its own twin")
check(round(by_normal[3023].lag.total_seconds() / 3600) == 62, "the Copilot-steer pair lags 62 hours")
check(round(by_normal[2925].lag.total_seconds() / 3600) == 1, "the terminal-size pair lags 1 hour")
check(got.digest_line() == "PARITY_LAG=pairs=2 median_lag=32h unpaired=0", f"digest line, got {got.digest_line()!r}")
check(any(line.startswith("PAIR app-launcher#3023 <-> app-launcher-lite#1092 lag=2d 14h first=lite")
          for line in lag.render(got)), "the pair line names the lag and which side merged first")

# ---- an empty week is a real zero ----

empty = report([], [])
check(empty.digest_line() == "PARITY_LAG=pairs=0 median_lag=none unpaired=0", f"empty week, got {empty.digest_line()!r}")

# ---- near misses are not pairs ----

same_files = ("src/x.py", "src/y.py")
miss = report([pr(1, "fix: stop the spinner from flickering", "2026-12-08T00:00:00Z", same_files)],
              [pr(2, "fix: show the unread badge on the tab", "2026-12-08T01:00:00Z", same_files)])
check(not miss.pairs and len(miss.unpaired) == 2, "the same files under an unrelated title is no pair")
miss = report([pr(1, "fix: queue a steer to a busy session", "2026-12-08T00:00:00Z", ("src/x.py",))],
              [pr(2, "fix: queue a steer to a busy Copilot session now", "2026-12-08T01:00:00Z", ("src/z.py",))])
check(lag.title_similarity("fix: queue a steer to a busy session", "fix: queue a steer to a busy Copilot session now") > 0.5
      and not miss.pairs, "a similar title over disjoint files is no pair")

# ---- one-to-one, window and exclusions ----

dup = report([pr(1, "fix: a thing", "2026-12-08T00:00:00Z"), pr(3, "fix: a thing", "2026-12-08T05:00:00Z")],
             [pr(2, "fix: a thing", "2026-12-08T01:00:00Z")])
check(len(dup.pairs) == 1 and len(dup.unpaired) == 1, "a PR joins at most one pair")

old = report([pr(1, "fix: a thing", "2026-11-20T00:00:00Z")], [pr(2, "fix: a thing", "2026-11-21T00:00:00Z")])
check(not old.pairs and not old.unpaired, "a pair that merged wholly before the window is not counted")
late = report([pr(1, "fix: a thing", "2026-11-25T00:00:00Z")], [pr(2, "fix: a thing", "2026-12-05T00:00:00Z")])
check(len(late.pairs) == 1 and not late.unpaired, "a twin merged before the window still pairs with a PR inside it")

vend = report([pr(1, "chore: re-vendor 3 components from project-scaffolding@abc", "2026-12-08T00:00:00Z")],
              [pr(2, "chore: re-vendor 3 components from project-scaffolding@abc", "2026-12-08T01:00:00Z")])
check(not vend.pairs and not vend.unpaired and vend.excluded == 2, "lock-step re-vendor PRs are excluded and counted")

kinds = report([pr(1, "chore: tidy a thing", "2026-12-08T00:00:00Z"), pr(2, "docs: explain a thing", "2026-12-08T00:00:00Z")], [])
check(not kinds.unpaired, "a one-sided chore or docs PR is not reported")

# ---- a one-sided PR is unpaired unless a counterpart is named ----

solo = report([pr(1, "feat: add a thing", "2026-12-08T00:00:00Z")], [])
check([p.ref for p in solo.unpaired] == [f"{N}#1"], "a one-sided feature with no counterpart is unpaired")
named = report([pr(1, "feat: add a thing", "2026-12-08T00:00:00Z", body=f"Lite counterpart: {L}#40")], [])
check(not named.unpaired, "a counterpart named on the PR's own line covers it")
via_issue = report([pr(1, "feat: add a thing", "2026-12-08T00:00:00Z", closing=(7,))], [],
                   read_issue=lambda repo, number: f"Parity: {lag.OWNER}/{L}#40")
check(not via_issue.unpaired, "a counterpart named in the closing issue covers it")
back = report([pr(1, "feat: add a thing", "2026-12-08T00:00:00Z", closing=(7,))], [],
              {N: [], L: [{"number": 40, "body": f"Counterpart of {N}#7"}]})
check(not back.unpaired, "an open sibling issue that names the closing issue covers it")
back = report([], [pr(5, "fix: lite only", "2026-12-08T00:00:00Z")], {N: [{"number": 9, "body": f"Parity with {L}#5"}], L: []})
check(not back.unpaired, "a sibling issue naming the PR itself covers it")
plain = report([pr(1, "feat: add a thing", "2026-12-08T00:00:00Z", body=f"Related: {L}#40")], [])
check(len(plain.unpaired) == 1, "a mention without counterpart wording is not a counterpart")


def broken(repo, number):
    raise lag.GhError("HTTP 502")


unread = report([pr(1, "feat: add a thing", "2026-12-08T00:00:00Z", closing=(7,))], [], read_issue=broken)
check(not unread.unpaired and len(unread.unread) == 1 and unread.digest_line().endswith("unpaired=0 unread=1"),
      f"an unreadable closing issue is unread, never unpaired or covered, got {unread.digest_line()!r}")

# ---- the window and the reads: unknown is its own state ----

full = [pr(i, "fix: a thing", "2026-12-08T00:00:00Z") for i in range(3)]
lag.PR_LIST_LIMIT = 3
check(not lag.window_complete(full, SINCE), "a full list that does not reach the window is incomplete")
check(lag.window_complete(full[:2], SINCE), "a list shorter than the cap is complete")
check(lag.window_complete([pr(1, "fix: x", "2026-11-01T00:00:00Z")] * 3, SINCE), "a full list reaching past the window is complete")
lag.fetch_merged = lambda repo: full
got = lag.digest_line(SINCE)
check(got.startswith("PARITY_LAG=unknown reason=") and "pairs=" not in got, f"a capped list is unknown, got {got!r}")


def run_main():
    with contextlib.redirect_stdout(io.StringIO()):
        return lag.main(["--since", "2026-12-03"])


def failing(repo):
    raise lag.GhError("HTTP 502")


lag.PR_LIST_LIMIT = 600
lag.fetch_merged = failing
check(lag.digest_line(SINCE).startswith("PARITY_LAG=unknown reason=HTTP 502"), "an unreadable list is unknown, never zero")
check(run_main() == 3, "unknown exits 3")
lag.fetch_merged = lambda repo: KNOWN[repo]
lag.fetch_open_issue_bodies = lambda repo: []
check(run_main() == 0, "a read that is established exits 0")

_h.report_and_exit("test_parity_lag")
