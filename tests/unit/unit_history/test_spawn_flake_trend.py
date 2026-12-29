"""Tests for the weekly spawn and flake trend (skills/_lib/unit_history/trend.py).

The merge gate runs only `new-test-value`; this trend is where a rise in a unit's spawns and an open flake
are still reported. Over seeded ledger rows and a throwaway repo it proves: a unit whose median spawns rose
against the week before is listed with both counts, an unchanged or lower one is not, a window with no gate run
is `unknown` with its reason rather than "no rise", a unit that both passed and failed on one tree is an open
flake with its age (and a later `Flake-Fixed` closes it only through the ratchet's own rule), the previous
burst's count rides along, and the printed lines name every part.

Run: `.venv/Scripts/python.exe tests/unit/unit_history/test_spawn_flake_trend.py` from the repo root (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402
from unit_history import trend  # noqa: E402

_h = CheckHarness()
check = _h.check

NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)


def at(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def unit_row(run: str, days_ago: float, unit: str, spawns: int, status: str = "pass", tree: str = "t1") -> dict:
    return {"kind": "unit", "label": "gate", "run_id": run, "utc": at(days_ago), "unit": unit, "spawns": spawns,
            "status": status, "wtree": tree}


# ---- spawns: a rise is listed, flat and lower are not ----
rows = [unit_row("a", 10, "steady", 4), unit_row("a", 10, "grows", 4), unit_row("a", 10, "shrinks", 9),
        unit_row("b", 2, "steady", 4), unit_row("b", 2, "grows", 5), unit_row("b", 2, "shrinks", 3),
        unit_row("b", 2, "only_now", 7)]
spawns = trend.spawn_trend(rows, NOW)
check(spawns["state"] == "ok" and spawns["rose"] == [{"unit": "grows", "previous": 4, "current": 5}],
      f"only the unit whose spawns rose is listed ({spawns})")
check(spawns["total"] == 19 and spawns["previous_total"] == 17, f"both windows' totals are kept ({spawns})")

# ---- the median, not one outlier run: a branch run that spawned more does not read as a rise ----
rows = [unit_row(f"p{n}", 9, "u", 3) for n in range(3)] + [unit_row(f"c{n}", 1, "u", 3) for n in range(3)]
rows.append(unit_row("outlier", 1, "u", 40))
check(trend.spawn_trend(rows, NOW)["rose"] == [], "one outlier run among steady ones does not move the median")

# ---- a skipped unit measured nothing: it is not a zero that makes the next run a rise ----
rows = [unit_row("a", 10, "u", 5), unit_row("a", 10, "v", 1), unit_row("b", 2, "v", 1), unit_row("b", 2, "u", 0, status="skip")]
skipped = trend.spawn_trend(rows, NOW)
check(skipped["state"] == "ok" and skipped["rose"] == [] and skipped["total"] == 1, f"a skipped row is not a measurement ({skipped})")

# ---- missing facts are their own state ----
none_now = trend.spawn_trend([unit_row("a", 10, "u", 5)], NOW)
check(none_now["state"] == "unknown" and "no gate run in the last 7 days" in none_now["reason"], f"no run this week ({none_now})")
none_before = trend.spawn_trend([unit_row("b", 2, "u", 5)], NOW)
check(none_before["state"] == "unknown" and "nothing to compare" in none_before["reason"],
      f"no run the week before: unknown, never 'no rise' ({none_before})")
check(trend.spawn_trend([], NOW)["state"] == "unknown", "an empty ledger is unknown")
check(trend.spawn_trend([{**unit_row("b", 2, "u", 5), "utc": "garbage"}], NOW)["state"] == "unknown",
      "a row with no readable time is ignored")

# ---- flakes: through the ratchet's own reading, in a throwaway repo ----
repo = init_repo()
try:
    (repo / ".fleet.toml").write_text("[test_value_ratchet]\nenabled = true\nlabel = \"gate\"\n", encoding="utf-8")
    flaky = [unit_row("f1", 3, "flaky", 1, "pass", "tree-a"), unit_row("f2", 3, "flaky", 1, "fail", "tree-a"),
             unit_row("g", 1, "steady", 2)]
    built = trend.build(repo, flaky, NOW)
    flakes = built["flakes"]
    check(flakes["state"] == "ok" and flakes["count"] == 1 and flakes["open"][0]["unit"] == "flaky"
          and flakes["open"][0]["age_days"] == 3, f"a pass and a fail on one tree is an open flake with its age ({flakes})")
    check(flakes["previous_count"] is None, "no earlier burst: nothing to compare")
    check(trend.build(repo, flaky, NOW, previous={"flakes": {"count": 0}})["flakes"]["previous_count"] == 0,
          "the previous burst's count rides along")
    check(trend.build(repo, [unit_row("g", 1, "steady", 2)], NOW)["flakes"]["count"] == 0, "no flake, no count")
    lines = trend.render(built)
    check(any(line.startswith("spawns: not confirmed") for line in lines) and any("open flaky: since" in line for line in lines),
          f"the printed lines name the unknown spawns and the open flake ({lines})")
    (repo / ".fleet.toml").write_text("[test_value_ratchet]\nenabled = false\n", encoding="utf-8")
    off = trend.build(repo, flaky, NOW)["flakes"]
    check(off["state"] == "unknown" and "not enabled" in off["reason"], f"a repo without the ratchet is unknown ({off})")
finally:
    remove_dir(repo)

# ---- render: the cap says how many were left out ----
many = {"spawns": {"state": "ok", "window_days": 7, "total": 9, "previous_total": 1,
                   "rose": [{"unit": f"u{n}", "previous": 1, "current": 2} for n in range(trend.LIST_CAP + 3)]},
        "flakes": {"state": "ok", "count": 0, "previous_count": 2, "open": []}}
text = trend.render(many)
check(sum(line.startswith("  rose") for line in text) == trend.LIST_CAP and any("3 more" in line for line in text)
      and any("previous burst: 2" in line for line in text), f"the list is capped and says what it left out ({text})")

_h.report_and_exit("test_spawn_flake_trend")
