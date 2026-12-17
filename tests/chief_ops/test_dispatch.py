"""chief_ops dispatch: the refusals, cmd_dispatch end to end with briefs, timeouts and fleet-wide jobs, assert_loopback, the board digest, issue refs and repo paths.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/chief_ops/test_dispatch.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from _suite import _CHIEF_SID, _WORKER_SID, REPO, _h, _session_card, check, co  # noqa: E402
from chief import brief_rules  # noqa: E402

# ---- refuse_dispatch: the three acceptance-criteria refusals -----------------

occupied = {"app-launcher": {"session_id": "s1", "status": "working", "agent": "claude"}}

check(
    co.refuse_dispatch("app-launcher", "start", occupied, 1, 3, False) is not None,
    "refuse_dispatch refuses an occupied repo",
)
check(
    co.refuse_dispatch("App-Launcher", "start", occupied, 1, 3, False) is not None,
    "refuse_dispatch's occupied check is case-insensitive",
)
check(
    co.refuse_dispatch("whatsapp-radar", "start", occupied, 3, 3, False) is not None,
    "refuse_dispatch refuses at/over the worker cap",
)
check(
    co.refuse_dispatch("whatsapp-radar", "start", occupied, 4, 3, False) is not None,
    "refuse_dispatch refuses over the worker cap",
)
check(
    co.refuse_dispatch("whatsapp-radar", "yolo", occupied, 1, 3, False) is not None,
    "refuse_dispatch refuses yolo without --yolo-confirmed",
)
check(
    co.refuse_dispatch("whatsapp-radar", "yolo", occupied, 1, 3, True) is None,
    "refuse_dispatch allows yolo with --yolo-confirmed",
)
check(
    co.refuse_dispatch("whatsapp-radar", "start", occupied, 1, 3, False) is None,
    "refuse_dispatch allows a clear dispatch",
)


# ---- cmd_dispatch end to end: chief can dispatch its own repo (#838) --------
#
# The unit checks above prove the predicate; these prove the wiring, which is
# where #838 actually lived -- `refuse_dispatch` was always correct, it was
# handed an occupancy map that counted the caller. Driven through the real
# `cmd_dispatch` against a stubbed transport, with the launcher's env stamp
# set exactly as a live session carries it.

_STATE_DIR = Path(tempfile.mkdtemp(prefix="chief_ops_dispatch_scope_"))
_OLD_STAMP = "2026-01-01T00:00:00Z"  # a mark long past the spawn-settle window
_SESSIONS_READ = {"available": True, "error": None}
_FRESH = {"stale": False, "age_seconds": 0.0}
_HOLD = _STATE_DIR / "chief-owner-asked.json"


def _run_dispatch(cards, env_sid, repo="fleet-config", number=838, brief_file=None,
                  jobs=None, allow_during_fleet_job=False, start_exc=None, model=None,
                  catalog=(), agy_catalog=(), effort=None, echo_effort=False, issue_state=None, worker_cap=3, scope=None, managed=None,
                  owner_asked=False, live_sessions=_SESSIONS_READ, freshness=_FRESH, keep_hold=False, plan_gate=False):
    posted = []
    requested = []
    _run_dispatch.start_timeout = None

    def _fake_request(base_url, path, method="GET", body=None, timeout=10.0):
        requested.append(path)
        if path == "/api/jobs":
            if isinstance(jobs, Exception):
                raise jobs
            return jobs if jobs is not None else {"jobs": []}
        if path == "/api/config":
            if isinstance(catalog, Exception):
                raise catalog
            if isinstance(agy_catalog, Exception):
                raise agy_catalog
            return {"model_catalog": {"codex": catalog, "antigravity": agy_catalog}}
        if path == "/api/board":
            board_payload = {"columns": {"claude_turn": cards, "your_turn": []}, **freshness}
            if live_sessions is not None:
                board_payload["live_sessions"] = live_sessions
            return board_payload
        if path == "/api/board/chief/settings":
            cap_settings = {"worker_cap": worker_cap}
            if scope is not None:
                cap_settings["worker_cap_scope"] = scope
            return {"settings": cap_settings}
        if path == "/api/board/issues/start":
            posted.append(body)
            _run_dispatch.start_timeout = timeout
            if start_exc is not None:
                raise start_exc
            launched = f"/issue-{body['mode']} {body['number']}"
            if "brief" in body:
                launched += " --brief E:/automation/app-launcher/webapp/briefs/0f.md"
            result = {"session": {"session_id": "spawned-1"}, "launched": launched}
            if echo_effort and "effort" in body:
                result["effort"] = body["effort"]
            return result
        raise AssertionError(f"unexpected path: {path}")

    prior_request, prior_mark = co.launcher._request, co.chief_managed.mark
    prior_fetch = co.launcher.fetch_issue_state
    prior_state_dir = os.environ.get("CLAUDE_HOOKS_STATE_DIR")
    os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(_STATE_DIR)  # the chief-managed marks, never the live ones
    marks = _STATE_DIR / "chief-managed.json"
    marks.unlink(missing_ok=True)
    (_STATE_DIR / "chief-dispatch-holds.json").unlink(missing_ok=True)  # each call is its own scenario
    if not keep_hold:
        _HOLD.unlink(missing_ok=True)
    if managed is not None:
        marks.write_text(managed if isinstance(managed, str) else json.dumps(
            managed if isinstance(managed, dict) else {sid: {"dispatched_at": _OLD_STAMP} for sid in managed}),
                         encoding="utf-8")
    prior_env = os.environ.get(co.LAUNCHER_SESSION_ID_ENV_VAR)
    co.launcher._request = _fake_request
    co.launcher.fetch_issue_state = lambda repo, number, owner=None: (
        issue_state if issue_state is not None else {"labels": [{"name": "enhancement"}]})
    co.chief_managed.mark = lambda *a, **k: {}
    if env_sid is None:
        os.environ.pop(co.LAUNCHER_SESSION_ID_ENV_VAR, None)
    else:
        os.environ[co.LAUNCHER_SESSION_ID_ENV_VAR] = env_sid
    try:
        args = argparse.Namespace(
            repo=repo, number=number, mode="start", model=model,
            brief_file=brief_file, yolo_confirmed=False, base_url=co.DEFAULT_BASE_URL,
            allow_during_fleet_job=allow_during_fleet_job, effort=effort, owner_asked=owner_asked,
            plan_gate=plan_gate,
        )
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = co.cmd_dispatch(args)
        _run_dispatch.last_output = out.getvalue()
        _run_dispatch.last_requested = requested
    finally:
        co.launcher._request, co.chief_managed.mark = prior_request, prior_mark
        co.launcher.fetch_issue_state = prior_fetch
        if prior_state_dir is None:
            os.environ.pop("CLAUDE_HOOKS_STATE_DIR", None)
        else:
            os.environ["CLAUDE_HOOKS_STATE_DIR"] = prior_state_dir
        if prior_env is None:
            os.environ.pop(co.LAUNCHER_SESSION_ID_ENV_VAR, None)
        else:
            os.environ[co.LAUNCHER_SESSION_ID_ENV_VAR] = prior_env
    return rc, posted


_chief_card = _session_card(project="fleet-config", label="chief", session_id=_CHIEF_SID)
_worker_card = _session_card(project="fleet-config", label="", session_id=_WORKER_SID)

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID)
check(rc == 0 and len(posted) == 1,
      "cmd_dispatch: chief dispatches fleet-config while its own session is live (#838)")

# The Settings worker cap is the only lane limit: read from the setting at each
# dispatch, counting every live non-chief session, a lane idle at a plan gate
# (a `your_turn` / `needs-you` card) included.
_lanes = [_session_card(project=f"repo-{i}", session_id=f"lane-{i}") for i in range(2)]
_plan_gated = _session_card(project="repo-9", session_id="lane-plan", status="needs-you")
rc, posted = _run_dispatch([_chief_card, *_lanes], _CHIEF_SID, worker_cap=3, scope="all")
check(rc == 0 and len(posted) == 1, "cmd_dispatch: 2 lanes under a cap of 3 dispatches")
rc, posted = _run_dispatch([_chief_card, *_lanes], _CHIEF_SID, worker_cap=2, scope="all")
check(rc == 1 and posted == [] and "REFUSED=at/over worker cap: 2/2 alive" in _run_dispatch.last_output
      and _run_dispatch.last_requested == ["/api/board/chief/settings", "/api/board", "/api/board/chief/settings"],
      "cmd_dispatch: lowering the cap to the live count refuses the next dispatch and stops nothing")
rc, posted = _run_dispatch([_chief_card, _lanes[0], _plan_gated], _CHIEF_SID, worker_cap=2, scope="all")
check(rc == 1 and posted == [] and "at/over worker cap: 2/2 alive" in _run_dispatch.last_output,
      "cmd_dispatch: a lane idle at a plan gate holds a slot like any live lane")

# The cap scope: `chief` (also the default when absent) counts only sessions the chief dispatched,
# so lanes the owner opened himself never block a dispatch; `all` counts them.
_own = [_session_card(project=f"own-{i}", session_id=f"own-{i}") for i in range(3)]
_mine = [_lanes[0]]
for _scope in ("chief", None):
    rc, posted = _run_dispatch([_chief_card, *_own, *_mine], _CHIEF_SID, worker_cap=2, scope=_scope,
                               managed=["lane-0"])
    check(rc == 0 and len(posted) == 1,
          f"cmd_dispatch: scope {_scope!r}: 3 owner-opened sessions do not use a slot (1 chief lane of 2)")
rc, posted = _run_dispatch([_chief_card, *_own, *_lanes], _CHIEF_SID, worker_cap=2, scope="chief",
                           managed=["lane-0", "lane-1"])
check(rc == 1 and posted == [] and "REFUSED=at/over worker cap: 2/2 alive" in _run_dispatch.last_output,
      "cmd_dispatch: scope chief: two chief lanes fill a cap of 2")
rc, posted = _run_dispatch([_chief_card, *_own, *_mine], _CHIEF_SID, worker_cap=2, scope="all", managed=["lane-0"])
check(rc == 1 and posted == [] and "at/over worker cap: 4/2 alive" in _run_dispatch.last_output,
      "cmd_dispatch: scope all: owner-opened sessions count again")
rc, posted = _run_dispatch([_chief_card, *_own, *_mine], _CHIEF_SID, worker_cap=2, scope="chief")
check(rc == 0 and len(posted) == 1,
      "cmd_dispatch: scope chief with no marks file yet counts nothing (nothing dispatched)")
for _label, _bad in (("a corrupt marks file", "{not json"), ("a marks file that is not a mapping", "[1]")):
    rc, posted = _run_dispatch([_chief_card, *_mine], _CHIEF_SID, worker_cap=2, scope="chief", managed=_bad)
    check(rc == 1 and posted == [] and "REFUSED=worker cap scope not confirmed" in _run_dispatch.last_output,
          f"cmd_dispatch: scope chief with {_label} is not confirmed, never counted as zero")
rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, worker_cap=2, scope="bogus")
check(rc == 1 and posted == [] and "worker cap scope not confirmed: worker_cap_scope 'bogus'" in _run_dispatch.last_output,
      "cmd_dispatch: an unknown scope value is not confirmed")
rc, posted = _run_dispatch([_chief_card, _session_card(project="tg", label="telegram:x", session_id="tg-1")],
                           _CHIEF_SID, worker_cap=1, scope="all")
check(rc == 0 and len(posted) == 1, "cmd_dispatch: neither the chief nor a telegram session counts in scope all")

# Worker cap 0 is ad-hoc mode: only a lane the owner asked for starts, one chief lane at a time.
rc, posted = _run_dispatch([_chief_card, *_own], _CHIEF_SID, worker_cap=0)
check(rc == 1 and posted == [] and "REFUSED=at/over worker cap: 0/0 alive; worker cap 0 is ad-hoc mode"
      in _run_dispatch.last_output and "--owner-asked" in _run_dispatch.last_output,
      "cmd_dispatch: cap 0 refuses an unmarked dispatch and the reason names cap 0")
for _scope in ("chief", "all"):
    rc, posted = _run_dispatch([_chief_card, *_own], _CHIEF_SID, worker_cap=0, scope=_scope, owner_asked=True)
    check(rc == 0 and len(posted) == 1,
          f"cmd_dispatch: cap 0 scope {_scope}: an owner-asked lane starts while no chief lane is live")
    rc, posted = _run_dispatch([_chief_card, *_mine], _CHIEF_SID, worker_cap=0, scope=_scope, managed=["lane-0"],
                               owner_asked=True)
    check(rc == 1 and posted == [] and "worker cap 0 allows one owner-asked lane at a time" in _run_dispatch.last_output
          and "lane-0" in _run_dispatch.last_output,
          f"cmd_dispatch: cap 0 scope {_scope}: a second owner-asked lane is refused while a chief lane is live")
# A spawn the Board does not list yet still counts, so two dispatches back to back start one lane.
_fresh = {"just-spawned": {"dispatched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}}
rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, worker_cap=0, managed=_fresh, owner_asked=True)
check(rc == 1 and posted == [] and "just-spawned" in _run_dispatch.last_output,
      "cmd_dispatch: cap 0: a just-dispatched lane not on the Board yet blocks a second one")
rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, worker_cap=0, managed=["long-gone"], owner_asked=True)
check(rc == 0 and len(posted) == 1, "cmd_dispatch: cap 0: an old mark with no live session holds nothing")
rc, posted = _run_dispatch([_chief_card, _worker_card], _CHIEF_SID, worker_cap=0, owner_asked=True)
check(rc == 1 and posted == [] and "repo already has a live session" in _run_dispatch.last_output,
      "cmd_dispatch: --owner-asked lifts the cap-0 refusal only, never the occupied-repo one")
rc, posted = _run_dispatch([_chief_card, *_lanes], _CHIEF_SID, worker_cap=2, scope="all", owner_asked=True)
check(rc == 1 and posted == [] and "REFUSED=at/over worker cap: 2/2 alive\n" in _run_dispatch.last_output,
      "cmd_dispatch: at cap 1 and above --owner-asked changes nothing")
for _bad_cap in ("many", False):
    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, worker_cap=_bad_cap, owner_asked=True)
    check(rc == 1 and posted == [] and "is not a whole number" in _run_dispatch.last_output,
          f"cmd_dispatch: worker_cap {_bad_cap!r} is not confirmed, never read as 0")
check(co.cli.build_parser("x").parse_args(["dispatch", "app-a", "1", "--owner-asked"]).owner_asked is True,
      "`chief_ops.py dispatch --owner-asked` is wired")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID,
                           issue_state={"labels": [{"name": "enhancement"}, {"name": "needs-owner"}]})
check(rc == 1 and posted == [] and "REFUSED=needs-owner: fleet-config#838" in _run_dispatch.last_output
      and "/api/board/issues/start" not in _run_dispatch.last_requested,
      "cmd_dispatch: a needs-owner issue is refused, no POST")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, issue_state={"error": "gh down"})
check(rc == 0 and len(posted) == 1 and "WARNING=owner-check-unknown reason=gh down" in _run_dispatch.last_output,
      "cmd_dispatch: an unreadable issue warns and dispatches; /issue-start's gate is the hard stop")

rc, posted = _run_dispatch([_chief_card, _worker_card], _CHIEF_SID)
check(rc == 1 and posted == [],
      "cmd_dispatch: a genuine second worker in the repo is still refused, no POST (#838)")

# A managed lane that moved its working folder still holds the repo it was dispatched for.
_moved_lane = _session_card(project="out", session_id="moved-lane")
_moved_marks = json.dumps({"moved-lane": {"repo": "fleet-config", "number": 1}})
rc, posted = _run_dispatch([_chief_card, _moved_lane], _CHIEF_SID, managed=_moved_marks)
check(rc == 1 and posted == [] and "REFUSED=repo already has a live session: moved-lane" in _run_dispatch.last_output,
      "cmd_dispatch: a managed lane in another folder still occupies its dispatched repo")
rc, posted = _run_dispatch([_chief_card, _moved_lane], _CHIEF_SID)
check(rc == 0 and len(posted) == 1,
      "cmd_dispatch: an unmanaged session in another folder does not occupy the repo")
for _label, _bad in (("a corrupt marks file", "{not json"), ("a marks file that is not a mapping", "[1]")):
    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, scope="all", managed=_bad)
    check(rc == 1 and posted == [] and "REFUSED=chief-managed state not confirmed" in _run_dispatch.last_output,
          f"cmd_dispatch: {_label} refuses even in scope all, never reading the repo as free")

rc, posted = _run_dispatch([_chief_card], None)
check(rc == 1 and posted == [],
      "cmd_dispatch: outside a launcher session nothing is excluded -- the "
      "guard does not weaken for a hand-run chief_ops")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr")
check(rc == 0 and len(posted) == 1,
      "cmd_dispatch: an unoccupied repo is unaffected by the exclusion")


# ---- cmd_dispatch --model: the grok alias reaches the launcher qualified ---

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="grok")
check(rc == 0 and posted[0].get("model") == "grok:grok-4.5",
      "cmd_dispatch: --model grok posts the launcher's grok:grok-4.5")

_CATALOG = [
    {"value": "gpt-6-luna", "label": "Luna", "available": True},
    {"value": "gpt-5.6-sol", "label": "Sol", "available": True},
    {"value": "gpt-6-astra", "label": "Astra", "available": False},
]

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="luna", catalog=_CATALOG)
check(rc == 0 and posted[0].get("model") == "codex:gpt-6-luna",
      "cmd_dispatch: --model luna posts the catalog's Luna slug, not a hard-coded one")

renamed = [{"value": "gpt-7-luna", "label": "Luna", "available": True}]
rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="Luna", catalog=renamed)
check(rc == 0 and posted[0].get("model") == "codex:gpt-7-luna",
      "cmd_dispatch: a new Luna release resolves with no code change (case-insensitive)")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="luna", catalog=[_CATALOG[1], _CATALOG[2]])
check(rc == 1 and posted == [] and "offered: Sol" in _run_dispatch.last_output,
      "cmd_dispatch: a family missing from the catalog is refused with the available list")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="luna", catalog=OSError("down"))
check(rc == 1 and posted == [] and "unreadable" in _run_dispatch.last_output,
      "cmd_dispatch: an unreadable catalog is refused, never guessed")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="gpt5.6", catalog=_CATALOG)
check(rc == 1 and posted == [] and "use --model luna" in _run_dispatch.last_output
      and "/api/board" not in _run_dispatch.last_requested,
      "cmd_dispatch: the retired gpt5.6 name is refused with the replacement, before any board read")

_AGY_CATALOG = [
    {"value": "gemini-4-neon", "label": "Gemini 4 Neon", "available": True, "efforts": ["low", "high", "xhigh"]},
    {"value": "gemini-pro-orchestrator-neon", "label": "Orchestrator (Neon)", "available": True, "efforts": []},
]

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="neon", agy_catalog=_AGY_CATALOG, echo_effort=True)
check(rc == 0 and posted[0].get("model") == "agy:gemini-4-neon" and posted[0].get("effort") == "xhigh"
      and "EFFORT=xhigh applied=yes" in _run_dispatch.last_output,
      "cmd_dispatch: --model neon posts the catalog's Neon family at xhigh, never the orchestrator")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="neon", effort="high", agy_catalog=_AGY_CATALOG)
check(rc == 0 and posted[0].get("effort") == "high", "cmd_dispatch: an explicit --effort wins over Neon's default")

newer = [{"value": "gemini-5-neon", "label": "Gemini 5 Neon", "available": True, "efforts": ["xhigh"]},
         {"value": "gemini-10-neon", "label": "Gemini 10 Neon", "available": True, "efforts": ["xhigh"]},
         _AGY_CATALOG[0]]
rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="Neon", agy_catalog=newer)
check(rc == 0 and posted[0].get("model") == "agy:gemini-10-neon",
      "cmd_dispatch: the highest available Neon version resolves with no code change")

lowonly = [dict(_AGY_CATALOG[0], efforts=["low", "high"])]
rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="neon", agy_catalog=lowonly)
check(rc == 0 and "effort" not in posted[0], "cmd_dispatch: a Neon family without xhigh is sent no default effort")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="neon", agy_catalog=[dict(_AGY_CATALOG[0], available=False)])
check(rc == 1 and posted == [] and "offered: none" in _run_dispatch.last_output,
      "cmd_dispatch: an unavailable Neon is refused with the available list")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="neon", agy_catalog=OSError("down"))
check(rc == 1 and posted == [] and "Antigravity catalog unreadable" in _run_dispatch.last_output,
      "cmd_dispatch: an unreadable Antigravity catalog is refused, never guessed")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="opus")
check("/api/config" not in _run_dispatch.last_requested,
      "cmd_dispatch: a Claude tier never reads the Codex catalog")
rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="opus")
check(rc == 0 and posted[0].get("model") == "opus",
      "cmd_dispatch: a non-alias model is posted as typed")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID)
check(rc == 0 and "model" not in posted[0],
      "cmd_dispatch: no --model sends no model key")


# ---- cmd_dispatch --effort: posted, and applied only when the launcher echoes it

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="opus", effort="high")
check(rc == 0 and posted[0].get("effort") == "high"
      and "EFFORT=high applied=not-confirmed reason=launcher did not echo effort" in _run_dispatch.last_output,
      "cmd_dispatch: --effort is posted; a launcher that ignores it is reported not-confirmed, never applied")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, model="opus", effort="medium", echo_effort=True)
check(rc == 0 and "EFFORT=medium applied=yes" in _run_dispatch.last_output,
      "cmd_dispatch: an effort the launcher echoes is reported applied")

check(co.dispatch.effort_outcome("high", {"effort": "medium"})
      == "EFFORT=high applied=not-confirmed reason=launcher reported medium",
      "effort_outcome: a different echoed effort is a mismatch, not applied")

rc, posted = _run_dispatch([_chief_card], _CHIEF_SID)
check(rc == 0 and "effort" not in posted[0] and "EFFORT=" not in _run_dispatch.last_output,
      "cmd_dispatch: no --effort sends no effort key and prints no EFFORT line")

try:
    with contextlib.redirect_stderr(io.StringIO()):
        co.cli.build_parser(co.__doc__).parse_args(["dispatch", "x", "1", "--effort", "max"])
    _max_refused = False
except SystemExit:
    _max_refused = True
check(_max_refused, "dispatch --effort max is rejected at parse time (max stays off)")


# ---- cmd_dispatch --brief-file: the brief rides the launch command (#944) ---
#
# A lane trusts only its launch command, so the brief has to reach the
# launcher in the dispatch POST itself. A missing/empty file is refused before
# any board read: spawning anyway would start a lane on the bare issue.

_brief_tmp = Path(tempfile.mkdtemp(prefix="chief-brief-"))
try:
    _brief = _brief_tmp / "brief.md"
    _brief.write_text("Queue: #944 then #953.\nShip each on green.\n", encoding="utf-8")
    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr",
                               brief_file=str(_brief))
    check(rc == 0 and len(posted) == 1
          and posted[0].get("brief", "").startswith("Queue: #944 then #953.\nShip each on green.\n"),
          "cmd_dispatch --brief-file: the file's text leads the POSTed `brief`")
    check("LAUNCHED=/issue-start 838 --brief " in _run_dispatch.last_output,
          "cmd_dispatch --brief-file: echoes the launcher's actual launch command")

    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr")
    check(rc == 0 and "brief" not in posted[0],
          "cmd_dispatch: no --brief-file -> no `brief` key, POST body unchanged")

    # A hand-written brief carries the no-plan-gate rule; --plan-gate swaps it for the opposite line.
    _standard = brief_rules.DISPATCH_BRIEF.read_text(encoding="utf-8")
    _waiver, _keep = brief_rules.no_plan_gate_rule(_standard), brief_rules.keep_plan_gate_rule(_standard)
    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, brief_file=str(_brief))
    check(rc == 0 and posted[0]["brief"].count(_waiver) == 1 and _keep not in posted[0]["brief"],
          "cmd_dispatch --brief-file: a brief with no plan-gate stance gets the no-plan-gate rule once")
    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, brief_file=str(_brief), plan_gate=True)
    check(rc == 0 and _keep in posted[0]["brief"] and _waiver not in posted[0]["brief"],
          "cmd_dispatch --plan-gate: the brief keeps the gate and carries no waiver")
    _stated = _brief_tmp / "stated.md"
    _stated.write_text("Build it.\nNo plan gate: the owner's call.\n", encoding="utf-8")
    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, brief_file=str(_stated))
    check(rc == 0 and _waiver not in posted[0]["brief"] and posted[0]["brief"].count("o plan gate") == 1,
          "cmd_dispatch --brief-file: a brief that already states a plan-gate stance is not given a second one")
    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, brief_file=str(_stated), plan_gate=True)
    check(rc == 0 and _keep in posted[0]["brief"],
          "cmd_dispatch --plan-gate: overrides a waiver the brief already states")
    _drained = brief_rules.render((REPO / "skills" / "_lib" / "chief" / "drain_brief.md").read_text(encoding="utf-8"))
    check(_waiver in _drained and brief_rules.with_plan_gate_stance(_drained, False) == _drained,
          "a drained lane's brief carries the no-plan-gate rule already, and dispatch adds none")
    _kept = brief_rules.with_plan_gate_stance(_drained, True)
    check(_keep in _kept and _waiver not in _kept and ". **No plan gate" not in _kept,
          "--plan-gate on a drained brief removes the numbered waiver line whole")

    (_brief_tmp / "empty.md").write_text("", encoding="utf-8")
    (_brief_tmp / "blank.md").write_text("  \n\t\n", encoding="utf-8")
    for _name, _expect in (("absent.md", "REFUSED=brief file unreadable"),
                           ("empty.md", "REFUSED=brief file is empty"),
                           ("blank.md", "REFUSED=brief file is empty")):
        rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr",
                                   brief_file=str(_brief_tmp / _name))
        check(rc == 1 and posted == [] and _run_dispatch.last_requested == []
              and _expect in _run_dispatch.last_output,
              f"cmd_dispatch --brief-file: {_name} is refused before any request")
finally:
    shutil.rmtree(_brief_tmp, ignore_errors=True)


# ---- an unread session list is neither zero lanes nor a free repo ------------
#
# When the launcher cannot read the session-host it still answers `/api/board`,
# with no live cards and `live_sessions.available: false`. Counting that would
# start a lane past the cap, on a repo another lane holds.

_unread = {"available": False, "error": "session-host unreachable"}
for _cap, _asked in ((0, True), (1, False), (3, False)):
    rc, posted = _run_dispatch([], _CHIEF_SID, worker_cap=_cap, owner_asked=_asked, live_sessions=_unread)
    _out = _run_dispatch.last_output
    check(rc == 1 and posted == [] and "REFUSED=sessions not read: session-host unreachable" in _out
          and "worker cap:" not in _out and "repo already has" not in _out,
          f"cmd_dispatch: cap {_cap} with an unread session list refuses with its own reason")
for _label, _section in (("no live_sessions section", None), ("a section without `available`", {"error": None})):
    rc, posted = _run_dispatch([], _CHIEF_SID, live_sessions=_section)
    check(rc == 1 and posted == [] and "REFUSED=sessions not read: " in _run_dispatch.last_output,
          f"cmd_dispatch: a Board payload with {_label} is not confirmed, never an empty fleet")


# ---- a stale Board copy can miss a lane just started -------------------------
#
# Past its read deadline the launcher answers with the last good board, marked
# `stale: true` with its age. No age is allowed, at any cap.

for _cap, _asked in ((0, True), (1, False), (3, False)):
    rc, posted = _run_dispatch([], _CHIEF_SID, worker_cap=_cap, owner_asked=_asked,
                               freshness={"stale": True, "age_seconds": 4.2})
    _out = _run_dispatch.last_output
    check(rc == 1 and posted == [] and "REFUSED=sessions stale: " in _out and "4.2s old" in _out
          and "retry" in _out and "sessions not read" not in _out,
          f"cmd_dispatch: cap {_cap} with a stale Board copy refuses with its own reason and age")
rc, posted = _run_dispatch([], _CHIEF_SID, freshness={})
check(rc == 1 and posted == [] and "REFUSED=sessions stale not ruled out" in _run_dispatch.last_output,
      "cmd_dispatch: a Board answer that does not say it is fresh is not confirmed")


# ---- cap 0: back-to-back owner-asked lanes ------------------------------------
#
# A lane just started, or whose start went unconfirmed, may not be on the Board
# nor in the chief-managed marks (the stubbed `mark` writes none), so the start
# itself holds the one cap-0 slot.

def _asked_lane(cards=(), repo="app-a", keep_hold=True, **kwargs):
    return _run_dispatch(list(cards), _CHIEF_SID, repo=repo, worker_cap=0, owner_asked=True,
                         keep_hold=keep_hold, **kwargs)


def _held(label, expect=True, **kwargs):
    rc, posted = _asked_lane(repo="app-b", **kwargs)
    refused = (rc == 1 and posted == []
               and "REFUSED=worker cap 0 allows one owner-asked lane at a time" in _run_dispatch.last_output)
    check(refused if expect else (rc == 0 and len(posted) == 1), label)


_asked_lane(keep_hold=False)
_held("cap 0: a second owner-asked lane is refused while the Board does not list the first")
_asked_lane(keep_hold=False, start_exc=TimeoutError("timed out"))
_held("cap 0: an unconfirmed first start still holds the one slot")
_asked_lane(keep_hold=False)
_listed = _session_card(project="elsewhere", session_id="spawned-1")
_held("cap 0: once the Board lists the lane the hold is over and the live-lane rails answer", expect=False,
      cards=[_listed])
_asked_lane(keep_hold=False)
_stamp = _STATE_DIR / "chief-inbox" / ".stopped-spawned-1.stamp"
_stamp.parent.mkdir(parents=True, exist_ok=True)
_stamp.write_text("", encoding="utf-8")
_held("cap 0: a lane the chief stopped holds nothing", expect=False)
_stamp.unlink()
try:
    _asked_lane(keep_hold=False,
                start_exc=co.urllib.error.HTTPError(co.DEFAULT_BASE_URL, 409, "Rejected", None, None))
except co.urllib.error.HTTPError:
    pass
_held("cap 0: a start the launcher rejected releases the hold", expect=False)
_HOLD.write_text(json.dumps({"at": time.time() - 600, "ref": "app-a#838", "sid": None}), encoding="utf-8")
_held("cap 0: an old hold has run out", expect=False)
_HOLD.write_text("{not json", encoding="utf-8")
rc, posted = _asked_lane(repo="app-b")
check(rc == 1 and posted == [] and "live chief lanes not confirmed" in _run_dispatch.last_output,
      "cap 0: an unreadable hold is not confirmed, never no hold")
_run_dispatch([], _CHIEF_SID, repo="app-a", worker_cap=3)
check(not _HOLD.exists(), "at cap 1 and above no owner-asked hold is taken")


# ---- cmd_dispatch timeout: an unconfirmed spawn is not a failure (#1329) ----
#
# The launcher spawns the lane even after a slow client gives up (22 s and 41 s
# observed), so a timed-out dispatch must say "poll sessions before retrying"
# instead of tracebacking -- the blind retry spawned a second lane. The POST
# gets its own long timeout, like JOBS_TIMEOUT, well above the observed 41 s.

_run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr")
check(getattr(co.dispatch, "DISPATCH_TIMEOUT", 0) >= 90.0
      and _run_dispatch.start_timeout == getattr(co.dispatch, "DISPATCH_TIMEOUT", None),
      "cmd_dispatch: the start POST uses DISPATCH_TIMEOUT (>= 90 s), not the 10 s default (#1329)")

for _label, _exc in (
    ("read timeout", TimeoutError("timed out")),
    ("connect timeout (URLError wrapping one)", co.urllib.error.URLError(TimeoutError("timed out"))),
):
    try:
        rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr", start_exc=_exc)
    except Exception as _raised:  # noqa: BLE001 - the pre-fix traceback is what's under test
        check(False, f"cmd_dispatch: {_label} must not raise ({type(_raised).__name__})")
        continue
    _out = _run_dispatch.last_output
    check(rc == 1 and len(posted) == 1 and "DISPATCH=unconfirmed reason=timeout" in _out
          and "sessions" in _out and "DISPATCHED" not in _out and "REFUSED" not in _out,
          f"cmd_dispatch: {_label} -> DISPATCH=unconfirmed with poll-sessions guidance (#1329)")

# A refused connection is a real failure, not an unconfirmed spawn: it still raises.
try:
    _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr",
                  start_exc=co.urllib.error.URLError(ConnectionRefusedError("refused")))
    check(False, "cmd_dispatch: a refused connection must still raise, not read as unconfirmed")
except co.urllib.error.URLError:
    check(True, "cmd_dispatch: a refused connection is not mislabelled unconfirmed (#1329)")

# A 5xx from the start endpoint does not prove nothing spawned: a 503 once spawned the
# lane, and the "failed" call's retry double-spawned it. It reads like a timeout.
for _code in (500, 502, 503, 504):
    _http = co.urllib.error.HTTPError(co.DEFAULT_BASE_URL, _code, "Service Unavailable", None, None)
    try:
        rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr", start_exc=_http)
    except Exception as _raised:  # noqa: BLE001 - the pre-fix raise is what's under test
        check(False, f"cmd_dispatch: HTTP {_code} must not raise ({type(_raised).__name__})")
        continue
    _out = _run_dispatch.last_output
    check(rc == 1 and len(posted) == 1 and f"DISPATCH=unconfirmed reason=http-{_code}" in _out
          and "sessions" in _out and "chief_managed.py mark" in _out
          and "DISPATCHED" not in _out and "REFUSED" not in _out,
          f"cmd_dispatch: HTTP {_code} -> DISPATCH=unconfirmed reason=http-{_code}, exit 1, no retry")

# A 4xx means the request was rejected: nothing spawned, still a plain failure.
for _code in (400, 404, 409):
    _http = co.urllib.error.HTTPError(co.DEFAULT_BASE_URL, _code, "Rejected", None, None)
    try:
        _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr", start_exc=_http)
        check(False, f"cmd_dispatch: HTTP {_code} must still raise, not read as unconfirmed")
    except co.urllib.error.HTTPError:
        check(True, f"cmd_dispatch: HTTP {_code} stays a plain failure")


# ---- fleet-wide jobs: warn on dispatch, refuse fleet-wide lanes (#1078) -----
#
# On 2026-09-27 a fleet-wide `/propagate-vendored` lane was dispatched while
# the scheduled cleanup-fleet-all run was mid-flight; its worktrees halted
# that run after 9 of 50 issues. `/api/jobs` is stubbed: every job carries
# `id` and `running`, exactly as the launcher reports them.

def _job(job_id, running):
    return {"id": job_id, "name": job_id, "running": running}


_JOBS_CLEANUP_RUNNING = {"jobs": [
    _job("insights-weekly", True),              # not fleet-wide: never warns
    _job("cleanup-fleet-all-weekly", True),
    _job("codebase-audit-fleet", False),
]}

check(co.running_fleet_jobs(_JOBS_CLEANUP_RUNNING) == ["cleanup-fleet-all-weekly"],
      "#1078 running_fleet_jobs: only running fleet-wide jobs, never a per-repo one")
check(co.running_fleet_jobs({"jobs": [_job(j, True) for j in (
          "codebase-audit-fleet", "design-sweep-fleet", "prompt-audit-fleet", "cleanup-fleet-docs")]})
      == ["codebase-audit-fleet", "design-sweep-fleet", "prompt-audit-fleet", "cleanup-fleet-docs"],
      "#1078 running_fleet_jobs: every fleet-wide id the issue names, cleanup-fleet-* included")
check(co.running_fleet_jobs({"jobs": []}) == [],
      "#1078 running_fleet_jobs: no jobs running is an empty list")

for _text, _expect in (("Run /propagate-vendored nav across adopters.", True),
                       ("Then run /cleanup-fleet documentation.", True),
                       ("Queue: #1082 then #1078.", False)):
    check(co.is_fleet_wide_brief(_text) is _expect,
          f"#1078 is_fleet_wide_brief({_text!r}) is {_expect}")

_fw_tmp = Path(tempfile.mkdtemp(prefix="chief-fleetjob-"))
try:
    _fw_brief = _fw_tmp / "fleet.md"
    _fw_brief.write_text("Run /propagate-vendored nav to every adopter.\n", encoding="utf-8")
    _plain_brief = _fw_tmp / "plain.md"
    _plain_brief.write_text("Queue: #12 then #13.\n", encoding="utf-8")

    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr",
                               brief_file=str(_plain_brief), jobs=_JOBS_CLEANUP_RUNNING)
    check(rc == 0 and len(posted) == 1
          and "WARNING=fleet-job-running job=cleanup-fleet-all-weekly" in _run_dispatch.last_output,
          "#1078 dispatch: a per-issue lane during a fleet job still dispatches, with the warning")

    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr",
                               brief_file=str(_fw_brief), jobs=_JOBS_CLEANUP_RUNNING)
    check(rc == 1 and posted == [] and "REFUSED=" in _run_dispatch.last_output
          and "cleanup-fleet-all-weekly" in _run_dispatch.last_output
          and "--allow-during-fleet-job" in _run_dispatch.last_output,
          "#1078 dispatch: a fleet-wide brief during a fleet job is refused, no POST, override named")

    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr",
                               brief_file=str(_fw_brief), jobs=_JOBS_CLEANUP_RUNNING,
                               allow_during_fleet_job=True)
    check(rc == 0 and len(posted) == 1
          and "WARNING=fleet-job-running" in _run_dispatch.last_output,
          "#1078 dispatch: --allow-during-fleet-job lets a fleet-wide brief through, still warned")

    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr",
                               brief_file=str(_fw_brief), jobs={"jobs": [_job("insights-weekly", True)]})
    check(rc == 0 and len(posted) == 1 and "WARNING=" not in _run_dispatch.last_output,
          "#1078 dispatch: no fleet job running -> no warning, fleet-wide brief dispatches")

    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr",
                               brief_file=str(_plain_brief), jobs=OSError("connection refused"))
    check(rc == 0 and len(posted) == 1
          and "WARNING=fleet-jobs-unknown" in _run_dispatch.last_output
          and "connection refused" in _run_dispatch.last_output,
          "#1078 dispatch: an unreadable jobs API is its own `unknown` warning, never 'none running'")

    rc, posted = _run_dispatch([_chief_card], _CHIEF_SID, repo="photo-ocr",
                               brief_file=str(_fw_brief), jobs=OSError("connection refused"))
    check(rc == 1 and posted == [],
          "#1078 dispatch: a fleet-wide brief with fleet-job state unknown is refused, not waved through")
finally:
    shutil.rmtree(_fw_tmp, ignore_errors=True)

_digest_board = {"columns": {"claude_turn": [], "your_turn": [], "other": []}}
check("fleet jobs running: cleanup-fleet-all-weekly"
      in co.format_board_digest(_digest_board, fleet_jobs=(["cleanup-fleet-all-weekly"], None)),
      "#1078 board digest lists running fleet jobs")
check("fleet jobs running: none"
      in co.format_board_digest(_digest_board, fleet_jobs=([], None)),
      "#1078 board digest says so when no fleet job is running")
check("fleet jobs running: ? (timed out)"
      in co.format_board_digest(_digest_board, fleet_jobs=(None, "timed out")),
      "#1078 board digest renders an unreadable jobs API as `?` with its reason")


def _run_board(jobs, quota=None):
    def _fake_request(base_url, path, method="GET", body=None, timeout=10.0):
        if path == "/api/board":
            return _digest_board
        if path == "/api/jobs":
            return jobs
        if path == "/api/rate-limits":
            return {"quota_lines": quota or []}
        raise AssertionError(f"unexpected path: {path}")
    prior = co.launcher._request
    co.launcher._request = _fake_request
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            co.cmd_board(argparse.Namespace(base_url=co.DEFAULT_BASE_URL, json=False))
    finally:
        co.launcher._request = prior
    return out.getvalue()


check("fleet jobs running: cleanup-fleet-all-weekly" in _run_board(_JOBS_CLEANUP_RUNNING),
      "#1078 `board` reads /api/jobs so every poll sees running fleet jobs")
_route_row = {"harness": "antigravity", "state": "available", "five_hour": {"used_percentage": 0.6}}
check("gemini_5h=0.6% " in _run_board(_JOBS_CLEANUP_RUNNING, [_route_row]),
      "`board` reads /api/rate-limits for the quota lines")


# ---- assert_loopback ---------------------------------------------------------

for good in ("https://127.0.0.1:8445/api/board", "http://localhost:8000/x", "http://[::1]:8445/y"):
    try:
        co.assert_loopback(good)
        ok = True
    except ValueError:
        ok = False
    check(ok, f"assert_loopback accepts {good!r}")

for bad in ("https://93.184.216.34:8445/api/board", "https://evil.example.com/api/board"):
    try:
        co.assert_loopback(bad)
        ok = False
    except ValueError:
        ok = True
    check(ok, f"assert_loopback rejects {bad!r}")


# ---- format_board_digest ------------------------------------------------------

board = {
    "columns": {
        "backlog": [{"number": 1}, {"number": 2}],
        "claude_turn": [_session_card()],
        "your_turn": [_session_card(project="whatsapp-radar", status="needs-you")],
        "other": [
            {"kind": "job", "job_name": "audit-fleet", "state": "failed"},
            {"repo": "app-launcher", "number": 528, "title": "tint follow-up"},
        ],
        "done": [{"number": 3}],
    },
    "github": {"available": True, "fetched_at": "2026-07-27T17:00:00Z", "error": None},
    "live_sessions": {"available": True, "error": None},
}
claude_row = {"harness": "claude", "state": "available", "stale": False,
              "weekly": {"used_percentage": 42.0, "resets_at": "2026-07-27T18:00:00Z"}}
codex_row = {"harness": "codex", "state": "available", "stale": False,
             "weekly": {"used_percentage": 7.0, "resets_at": "2026-07-27T19:00:00Z"}}
gemini_row = {"harness": "antigravity", "state": "available", "stale": False,
              "five_hour": {"used_percentage": 0.6, "resets_at": "2026-07-27T20:00:00Z"},
              "weekly": {"used_percentage": 18.7, "resets_at": "2026-07-30T07:00:00Z"}}
digest = co.format_board_digest(board, quota=([claude_row, codex_row], None))
lines = digest.splitlines()
check(len(lines) <= 12, f"format_board_digest stays within ~12 lines (got {len(lines)})")
check(lines[0] == "backlog=2 claude_turn=1 your_turn=1 other=2 done=1",
      f"format_board_digest leads with the counts line (got {lines[0]!r})")
check(any("app-launcher" in l for l in lines), "format_board_digest lists the live session")
check(any("audit-fleet" in l for l in lines), "format_board_digest lists the job card")
check(any(l == "rate_limit_7d=42.0% resets=2026-07-27T18:00:00Z" for l in lines),
      "format_board_digest carries the claude weekly rate-limit line from quota_lines")
check(not any("gemini" in l for l in lines), "no antigravity row, no Gemini line")
check("None" not in digest, "a fully-readable board prints no `None` anywhere")
check(not any(l.startswith("unknown:") for l in lines), "a fully-readable board carries no unknown line")

# fleet-config#840: an unfetched GitHub cache reads as empty lists — the digest
# must say unknown, never a plausible `backlog=0`.
unfetched = {
    "columns": {"backlog": [], "claude_turn": [_session_card()], "your_turn": [],
                "other": [{"kind": "job", "job_name": "audit-fleet", "state": "failed"}], "done": []},
    "github": {"available": False, "fetched_at": None, "error": None},
    "live_sessions": {"available": True, "error": None},
}
digest = co.format_board_digest(unfetched)
lines = digest.splitlines()
check("backlog=0" not in digest, "an unfetched github cache never renders as backlog=0")
check(lines[0] == "backlog=? claude_turn=1 your_turn=0 other=? done=?",
      f"github-sourced counts render `?`, session counts stay real (got {lines[0]!r})")
check(any(l.startswith("unknown:") and "github" in l and "never fetched" in l for l in lines),
      "the digest says why the github counts are unknown (never fetched)")
first_fetch_failed = dict(unfetched, github={"available": False, "fetched_at": None, "error": "gh: auth"})
lines = co.format_board_digest(first_fetch_failed).splitlines()
check(lines[0].startswith("backlog=? "), "a first fetch that failed still renders the github counts `?`")
check(any("last attempt failed: gh: auth" in l for l in lines),
      "a failed first fetch is distinguished from never fetched")

# A refresh that failed after an earlier good fetch: the lists are real (older)
# data, so the counts stand, but the failure is named.
failed_refresh = dict(board, github={"available": True, "fetched_at": "2026-07-27T17:00:00Z",
                                     "error": "gh: HTTP 502"})
digest = co.format_board_digest(failed_refresh)
lines = digest.splitlines()
check(lines[0].startswith("backlog=2 "), "a failed refresh over good cached data keeps the real counts")
check(any("last fetch failed" in l and "HTTP 502" in l and "2026-07-27T17:00:00Z" in l for l in lines),
      "a failed refresh is named, with the error and the age of the data shown")

# A genuine zero is still a zero.
empty_but_fetched = dict(board, columns={"backlog": [], "claude_turn": [], "your_turn": [],
                                         "other": [], "done": []})
lines = co.format_board_digest(empty_but_fetched).splitlines()
check(lines[0] == "backlog=0 claude_turn=0 your_turn=0 other=0 done=0",
      f"a fetched, genuinely empty board renders real zeros (got {lines[0]!r})")

# #840 comment: an unreadable session-host must not read as `claude_turn=0 your_turn=0`.
no_host = dict(board, columns=dict(board["columns"], claude_turn=[], your_turn=[]),
               live_sessions={"available": False, "error": "session-host unreachable"})
digest = co.format_board_digest(no_host)
lines = digest.splitlines()
check(lines[0] == "backlog=2 claude_turn=? your_turn=? other=2 done=1",
      f"an unreadable session-host renders the turn counts `?` (got {lines[0]!r})")
check(any("live_sessions" in l and "session-host unreachable" in l for l in lines),
      "the digest names the session-host error")

# An older launcher build that doesn't send a source section at all: absent is
# unknown, never "fetched". Every count token must be gated on some source, so
# a bare `{}` payload can't produce a single plausible number — the property
# that stops a future count from being added without an availability check.
digest = co.format_board_digest({})
lines = digest.splitlines()
check(lines[0] == "backlog=? claude_turn=? your_turn=? other=? done=?",
      f"a payload with no source sections renders every count `?` (got {lines[0]!r})")
check(any("not reported" in l for l in lines), "an absent source section is reported as not reported")
check("None" not in digest, "an empty payload prints no `None` anywhere")


def _quota_digest(*rows):
    return co.format_board_digest(board, quota=(list(rows), None))


check(any(l == "rate_limit_7d=? resets=? (no claude quota row reported)" for l in _quota_digest().splitlines()),
      "no claude row renders the rate limit `?`")

# The quota row exists but carries no reading.
digest = _quota_digest({"harness": "claude", "state": "error", "reason": "consumer_contract_unavailable",
                        "weekly": {"used_percentage": None, "resets_at": None}})
check("None" not in digest, "an unreadable quota row prints no `None%`")
check("None" not in _quota_digest({"harness": "claude", "weekly": {}}),
      "a quota row with no state/reason prints no `None`")
check(any(l.startswith("rate_limit_7d=? resets=?") and "consumer_contract_unavailable" in l
          for l in digest.splitlines()),
      "an unreadable quota row renders `?` and names its reason")
check(any(l.startswith("rate_limit_7d=42.0% ") and "stale" in l
          for l in _quota_digest(dict(claude_row, stale=True)).splitlines()),
      "a stale quota reading keeps its value but is marked stale")

# The Gemini line: both windows when the row is readable, its state when not.
check("gemini_5h=0.6% resets=2026-07-27T20:00:00Z gemini_7d=18.7% resets=2026-07-30T07:00:00Z"
      in _quota_digest(claude_row, gemini_row).splitlines(),
      "an antigravity row prints both Gemini windows with their reset times")
check("gemini_5h=? resets=? gemini_7d=18.7% resets=2026-07-30T07:00:00Z"
      in _quota_digest(dict(gemini_row, five_hour=None)).splitlines(),
      "a window the CLI did not report is `?`, not a number")
for state in ("unknown", "stale"):
    row = dict(gemini_row, state=state, stale=state == "stale", reason="agy_usage_unreadable")
    check(f"gemini_5h=? gemini_7d=? ({state}: agy_usage_unreadable)" in _quota_digest(row).splitlines(),
          f"an {state} antigravity row prints its state, not the numbers it carries")
lines = co.format_board_digest(board, quota=(None, "timed out")).splitlines()
check("rate_limit_7d=? resets=? (rate limits unreadable: timed out)" in lines
      and "gemini_5h=? gemini_7d=? (rate limits unreadable: timed out)" in lines,
      "unreadable rate limits leave both lines unknown, never omitted as if absent")


# ---- parse_issue_ref / _fmt_age -----------------------------------------------

check(co.parse_issue_ref("app-launcher#528") == ("app-launcher", 528), "parse_issue_ref splits repo#number")
try:
    co.parse_issue_ref("no-hash-here")
    bad_ref_raised = False
except ValueError:
    bad_ref_raised = True
check(bad_ref_raised, "parse_issue_ref raises on a malformed ref")

check(co._fmt_age(90) == "1m", "_fmt_age renders sub-hour as minutes")
check(co._fmt_age(3700) == "1h", "_fmt_age renders sub-day as hours")
check(co._fmt_age(90000) == "1d", "_fmt_age renders multi-day as days")
check(co._fmt_age(None) == "?", "_fmt_age tolerates unparseable input")


# ---- resolve_repo_path --------------------------------------------------------

fake_repos = {"app-launcher": "/fleet/app-launcher", "photo-ocr": "/fleet/photo-ocr"}

check(
    co.resolve_repo_path("app-launcher", fake_repos) == Path("/fleet/app-launcher").resolve(),
    "resolve_repo_path resolves an exact registry name",
)
check(
    co.resolve_repo_path("App-Launcher", fake_repos) == Path("/fleet/app-launcher").resolve(),
    "resolve_repo_path resolves a registry name case-insensitively",
)
try:
    co.resolve_repo_path("no-such-repo", fake_repos)
    unknown_raised = False
except ValueError:
    unknown_raised = True
check(unknown_raised, "resolve_repo_path raises on an unknown repo name")

shutil.rmtree(_STATE_DIR, ignore_errors=True)
_h.report_and_exit("test_dispatch")
