"""chief_ops admission queue: past three live lanes only light work starts, and only on a machine that is not busy.

The rule (`skills/_lib/chief/admission.py`), the default weight, the load cache and the weight
dispatch reads (given, plan row, default). Load readings and the issue fetch are fakes; the plan
lives in the suite's throwaway state dir. Drain's skip-and-continue is in test_drain.py.

Run: `.venv/Scripts/python.exe tests/chief_ops/test_admission.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import argparse
import shutil
import tempfile
from pathlib import Path

from _suite import _h, check, co  # noqa: E402

# isort: split
import chief_plan  # noqa: E402
from chief import admission, dispatch  # noqa: E402

_IDLE = admission.Load(cpu_pct=20.0, free_gb=16.0)


def _never(*_a):
    raise AssertionError("read below three lanes")


def _refuse(lanes, weight, load=_IDLE, settings=None):
    return admission.refusal(lanes, lambda: (weight, "given"), settings or {}, load=lambda: load)


# ---- the rule ----------------------------------------------------------------------

check(admission.refusal(2, _never, {}, load=_never) == (None, None),
      "under three live lanes any weight starts, with no weight or load read")
reason, line = _refuse(3, "heavy")
check(reason == "queued: heavy slots full (3 lanes live; past 3 only light work starts)"
      and line == "WEIGHT=heavy source=given",
      f"3 lanes live: a 4th heavy lane waits with a clear reason (got {reason!r})")
check(_refuse(3, "heavy", load=_never)[0] is not None, "a heavy lane waits without reading the load")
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

_h.report_and_exit("test_admission")
