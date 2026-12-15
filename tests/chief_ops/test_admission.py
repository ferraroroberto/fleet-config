"""chief_ops admission queue: heavy work waits at the heavy limit, and past three live lanes a start needs an idle machine.

The rule (`skills/_lib/chief/admission.py`), the default weight, the load cache and the weight
dispatch reads (given, plan row, default). Load readings and the issue fetch are fakes; the plan
lives in the suite's throwaway state dir. Drain's skip-and-continue is in test_drain.py.

Run: `.venv/Scripts/python.exe tests/chief_ops/test_admission.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import argparse
import contextlib
import io
import shutil
import tempfile
from pathlib import Path

from _suite import _h, check, co  # noqa: E402

# isort: split
import chief_managed  # noqa: E402
import chief_plan  # noqa: E402
from chief import admission, dispatch  # noqa: E402

_IDLE = admission.Load(cpu_pct=20.0, free_gb=16.0)


def _never(*_a):
    raise AssertionError("read below three lanes")


def _refuse(lanes, weight, load=_IDLE, settings=None, heavy=None):
    """`heavy` is how many of the live lanes are heavy; None is a caller that did not count them."""
    counted = {} if heavy is None else {"heavy_lanes": lambda: heavy}
    return admission.refusal(lanes, lambda: (weight, "given"), settings or {}, load=lambda: load, **counted)


# ---- the rule ----------------------------------------------------------------------

check(admission.refusal(2, _never, {}, load=_never) == (None, None),
      "under three live lanes any weight starts, with no weight or load read")
check(_refuse(3, "heavy", heavy=0) == (None, "WEIGHT=heavy source=given"),
      "3 light lanes live: a heavy lane starts on an idle machine")
reason, line = _refuse(3, "heavy", heavy=3, load=_never)
check(reason == "queued: heavy slots full (3 heavy lanes live; limit 3)" and line == "WEIGHT=heavy source=given",
      f"3 heavy lanes live: a 4th heavy lane waits, without reading the load (got {reason!r})")
check(_refuse(3, "light", heavy=3)[0] is None, "3 heavy lanes live: a light lane still starts")
reason, _ = _refuse(5, "heavy", heavy=2, load=admission.Load(cpu_pct=90.0, free_gb=16.0))
check(reason is not None and reason.startswith("queued: machine busy"),
      f"a heavy lane past the third waits on a busy machine, with its own reason (got {reason!r})")
reason, _ = _refuse(3, "heavy")
check(reason == "queued: heavy slots full (3 lanes live, heavy ones not counted; limit 3)",
      f"a caller that counted no heavy lanes counts every lane as heavy (got {reason!r})")

# ---- the heavy limit setting --------------------------------------------------------

check(_refuse(1, "heavy", heavy=1, settings={admission.HEAVY_MAX_KEY: 1})[0]
      == "queued: heavy slots full (1 heavy lanes live; limit 1)", "a limit under three holds below three lanes")
check(_refuse(4, "heavy", heavy=4, settings={admission.HEAVY_MAX_KEY: 5})[0] is None, "a higher limit admits more")
for _bad in ("lots", 0, 2.5, True, None):
    reason, _ = _refuse(0, "heavy", heavy=0, settings={admission.HEAVY_MAX_KEY: _bad})
    check(reason == f"queued: heavy limit unreadable (admission_heavy_max {_bad!r} is not a whole number of 1 or more)",
          f"an invalid heavy limit refuses heavy work with its own reason (got {reason!r})")
check(_refuse(1, "light", settings={admission.HEAVY_MAX_KEY: "lots"})[0] is None,
      "light work does not depend on the heavy limit")

# ---- how many live lanes are heavy --------------------------------------------------

_queue = [{"repo": "app", "ref": "#2", "weight": "heavy"}, {"repo": "app", "ref": "#3", "weight": "light"}]
_marks = {"given": {"repo": "app", "number": 2, "weight": "light"}, "planned": {"repo": "APP", "number": 3},
          "unplanned": {"repo": "tool", "number": 9}}


def _by_name(repo):
    if repo == "tool":
        return Path(__file__).parent  # no tests/e2e under it
    raise ValueError("unknown fleet repo")


def _count(lanes, queue=_queue):
    return admission.heavy_lane_count(lanes, _marks, queue, resolve=_by_name)


check(_count({"given": "app"}) == 0, "the weight a lane was dispatched with wins over the plan row")
check(_count({"planned": "app"}) == 0, "else the plan row's weight counts, repo matched in any case")
check(_count({"unplanned": "x"}) == 0, "else the dispatched repo's default, not the card's folder")
check(_count({"owner": "tool"}) == 0 and _count({"owner": "nowhere"}) == 1 and _count({"owner": ""}) == 1,
      "an unmarked lane takes its folder's default; an unknown or missing folder is heavy")
check(_count({"planned": "app", "unplanned": "x"}, queue=None) == 2,
      "with the plan unreadable a lane with no recorded weight counts as heavy")
check(_refuse(3, "light") == (None, "WEIGHT=light source=given"), "3 lanes live: a light lane on an idle machine starts")
check(_refuse(5, "light")[0] is None, "cap 6 with 5 lanes live: a 6th light lane still starts")
reason, _ = _refuse(3, "light", admission.Load(cpu_pct=90.0, free_gb=16.0))
check(reason == "queued: machine busy cpu=90% free=16.0GB (limits cpu<=75% free>=4GB)",
      f"above the CPU threshold no lane past the third starts, and the reason says so (got {reason!r})")
reason, _ = _refuse(3, "light", admission.Load(cpu_pct=10.0, free_gb=1.5))
check(reason is not None and "free=1.5GB" in reason, "below the free-memory threshold no lane past the third starts")
reason, _ = _refuse(3, "light", admission.Load(error="cpu unreadable (x)"))
check(reason == "queued: machine busy (load unknown: cpu unreadable (x))",
      f"a load reading that can't be taken does not admit a lane (got {reason!r})")
check(_refuse(3, "light", admission.Load(cpu_pct=90.0, free_gb=16.0), {admission.CPU_MAX_KEY: 95})[0] is None,
      "the CPU threshold comes from the chief settings")
reason, _ = _refuse(3, "light", settings={admission.FREE_MEM_MIN_KEY: "lots"})
check(reason is not None and "thresholds unreadable" in reason, "an unreadable threshold setting counts as busy")
check(admission.wait_reason("x\nREFUSED=queued: heavy slots full (3)\n") == "heavy slots full (3)"
      and admission.wait_reason("REFUSED=at/over worker cap: 3/3 alive") is None,
      "wait_reason tells an admission wait from any other refusal")

# ---- the default weight ---------------------------------------------------------------

_e2e_repo = Path(tempfile.mkdtemp(prefix="chief_admission_repo_"))
(_e2e_repo / "tests" / "e2e").mkdir(parents=True)
_bare_repo = Path(tempfile.mkdtemp(prefix="chief_admission_bare_"))
check(admission.default_weight("x", None, (), resolve=lambda _r: _e2e_repo) == "heavy",
      "a repo with an e2e tier is heavy")
check(admission.default_weight("x", None, (), resolve=lambda _r: _bare_repo) == "light",
      "a repo without an e2e tier is light")
check(admission.default_weight("x", "run /propagate-vendored nav", (), resolve=lambda _r: _bare_repo) == "heavy",
      "a propagation across adopters is heavy")
check(admission.default_weight("x", None, ("documentation",), resolve=lambda _r: _e2e_repo) == "light",
      "documentation work is light even in a repo with an e2e tier")


def _unknown_repo(_repo):
    raise ValueError("unknown fleet repo")


check(admission.default_weight("x", None, (), resolve=_unknown_repo) == "heavy",
      "a repo that cannot be resolved counts as heavy")
shutil.rmtree(_e2e_repo, ignore_errors=True)
shutil.rmtree(_bare_repo, ignore_errors=True)

# ---- the load cache -------------------------------------------------------------------

_ticks = iter([0.0, 1.0, 100.0, 101.0])
_samples = []
_prior_sample = admission._sample_load
admission._cache = (0.0, None)
admission._sample_load = lambda: _samples.append(1) or _IDLE
try:
    for _ in range(3):
        admission.read_load(lambda: next(_ticks))
finally:
    admission._sample_load = _prior_sample
    admission._cache = (0.0, None)
check(len(_samples) == 2, "one reading serves a drain pass, and a stale one is taken again")

# ---- the weight dispatch reads: given, then the plan row, then the default ---------------

_prior_fetch = co.launcher.fetch_issue_state
co.launcher.fetch_issue_state = lambda repo, number, owner=None: {"labels": [{"name": "documentation"}]}
try:
    _args = argparse.Namespace(repo="fleet-config", number=838, weight="heavy")
    check(dispatch._lane_weight(_args, None) == ("heavy", "given"), "a weight given to dispatch wins")
    _args.weight = None
    check(dispatch._lane_weight(_args, None) == ("light", "default"),
          "with no weight anywhere, a documentation issue defaults to light")
    _plan = chief_plan.empty_plan()
    chief_plan.add_item(_plan, "fleet-config#838", "t", weight="heavy")
    chief_plan.update(chief_plan.plan_file(), lambda doc: doc.update(_plan), reset=True)
    check(dispatch._lane_weight(_args, None) == ("heavy", "plan"), "with no --weight the plan row's weight decides")
finally:
    co.launcher.fetch_issue_state = _prior_fetch

# ---- a dispatch beside three live lanes: what counts, and what the new lane records -----

_live = [{"session_id": f"live-{n}", "project": "app", "alive": True, "kind": "pty"} for n in range(3)]


def _dispatch_beside(weight_of_live, settings=None):
    """`(posted, output)` for one heavy dispatch with three chief lanes of `weight_of_live` running."""
    for card in _live:
        chief_managed.mark(card["session_id"], "app", 1, weight=weight_of_live)
    cards, posted = list(_live), []

    def _request(base_url, path, method="GET", body=None, timeout=10.0):
        if path == "/api/board":
            return {"columns": {"claude_turn": cards, "your_turn": []},
                    "live_sessions": {"available": True}, "stale": False}
        if path == "/api/board/chief/settings":
            return {"settings": {"worker_cap": 6, **(settings or {})}}
        if path == "/api/jobs":
            return {"jobs": []}
        posted.append(body)
        cards.append({**_live[0], "session_id": "new-lane"})
        return {"session": {"session_id": "new-lane"}}

    args = argparse.Namespace(repo="fleet-config", number=838, mode="start", model=None, effort=None,
                              brief_file=None, yolo_confirmed=False, owner_asked=False, weight="heavy",
                              allow_during_fleet_job=False, base_url=co.DEFAULT_BASE_URL)
    co.launcher._request = _request
    with contextlib.redirect_stdout(io.StringIO()) as out:
        dispatch.cmd_dispatch(args)
    return posted, out.getvalue()


_prior = co.launcher._request, co.launcher.fetch_issue_state, admission.read_load
co.launcher.fetch_issue_state = lambda repo, number, owner=None: {"state": "OPEN", "labels": []}
admission.read_load = lambda: _IDLE
try:
    chief_managed.state_file().unlink(missing_ok=True)
    posted, out = _dispatch_beside("light")
    check(len(posted) == 1, f"dispatch: a heavy lane starts beside three light ones (got {out!r})")
    check((chief_managed.read_marks()[0] or {}).get("new-lane", {}).get("weight") == "heavy",
          "dispatch: the weight given to it is recorded on the lane's mark")
    chief_managed.state_file().unlink(missing_ok=True)
    posted, out = _dispatch_beside("heavy")
    check(posted == [] and "heavy slots full (3 heavy lanes live; limit 3)" in out,
          f"dispatch: a heavy lane waits beside three heavy ones (got {out!r})")
    chief_managed.state_file().unlink(missing_ok=True)
    posted, out = _dispatch_beside("heavy", {admission.HEAVY_MAX_KEY: 4})
    check(len(posted) == 1, f"dispatch: the heavy limit comes from the chief settings (got {out!r})")
finally:
    co.launcher._request, co.launcher.fetch_issue_state, admission.read_load = _prior

_h.report_and_exit("test_admission")
