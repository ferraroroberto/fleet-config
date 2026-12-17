"""`chief_ops.py dispatch`: the model, effort and brief it accepts, its refusals and the one start POST.

The refusals are decided by `rails` from facts read through `launcher`; `drain` dispatches through the
same `cmd_dispatch`. Sibling modules are reached by module attribute, as in `commands`.
"""

from __future__ import annotations

import argparse
import re
import time
import urllib.error
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import chief_managed
import chief_plan
from fleet_core import state_rows

from . import (
    admission,
    brief_rules,
    digest,
    folder_trust,
    launcher,
    owner_hold,
    rails,
    repo_hold,
)
from .models import (
    AGY_DEFAULT_EFFORT,
    AGY_FAMILIES,
    CLAUDE_MODELS,
    CODEX_FAMILIES,
    DISPATCH_MODEL_ALIASES,
)

# `POST /api/board/issues/start` spawns the PTY before answering: 12.5/15.8/22.5/
# 41.2 s under load. A client that gives up at the 10 s
# default leaves the server spawning anyway, and a blind retry then double-spawns.
DISPATCH_TIMEOUT = 120.0


# Retired names, refused rather than guessed at: the Board reads an unprefixed
# value as a Claude tier and would 400 with an opaque `unknown model`.
RETIRED_DISPATCH_MODELS = {"gpt5.6": "luna"}


def catalog_agent(model: Optional[str]) -> Optional[str]:
    """The launcher catalog (`/api/config` `model_catalog` key) a `--model` family resolves
    against, `None` for every value that is posted as typed."""
    key = (model or "").lower()
    if key in CODEX_FAMILIES:
        return "codex"
    return "antigravity" if key in AGY_FAMILIES else None


# The launcher's provider prefix on a non-Claude model, and the agent it runs on.
_PROVIDER_AGENTS = {"agy": "antigravity", "codex": "codex", "grok": "grok"}


def lane_agent(model: Optional[str]) -> str:
    """The agent a launcher-qualified `model` runs on; an unprefixed or absent model is a Claude tier."""
    provider, sep, _ = (model or "").partition(":")
    return _PROVIDER_AGENTS.get(provider.lower(), "claude") if sep else "claude"


def _agy_entry(family: str, offered: List[dict]) -> Optional[dict]:
    """The offered Antigravity entry `gemini-<N>-<family>` with the highest N, else None."""
    pattern = re.compile(rf"gemini-(\d+(?:\.\d+)*)-{re.escape(family)}")
    found = []
    for entry in offered:
        match = pattern.fullmatch(str(entry.get("value", "")))
        if match:
            found.append((tuple(int(part) for part in match.group(1).split(".")), entry))
    return max(found, key=lambda pair: pair[0])[1] if found else None


def resolve_dispatch_model(model: str, catalog: Optional[List[dict]], catalog_error: str = "") -> str:
    """The launcher-qualified model for a chief `--model` value, or ValueError
    naming why it can't be sent. `catalog` is only consulted for a Codex or
    Antigravity family; every other value is posted as typed."""
    key = model.lower()
    if key in RETIRED_DISPATCH_MODELS:
        raise ValueError(
            f"--model {model} is retired (the name goes stale with every release); "
            f"use --model {RETIRED_DISPATCH_MODELS[key]}"
        )
    if key in DISPATCH_MODEL_ALIASES:
        return DISPATCH_MODEL_ALIASES[key]
    agent = catalog_agent(key)
    if agent is None:
        return model
    name = "Codex" if agent == "codex" else "Antigravity"
    if catalog is None:
        raise ValueError(f"--model {model} not resolved: launcher {name} catalog unreadable ({catalog_error})")
    offered = [entry for entry in catalog if entry.get("available")]
    if agent == "antigravity":
        entry = _agy_entry(key, offered)
        if entry is not None:
            return f"agy:{entry['value']}"
    else:
        for entry in offered:
            if str(entry.get("label", "")).lower() == key and entry.get("value"):
                return f"codex:{entry['value']}"
    names = ", ".join(str(e.get("label")) for e in offered) or "none"
    raise ValueError(f"--model {model} matches no available {name} model in the launcher catalog (offered: {names})")


def board_default_model(saved: Any) -> Tuple[Optional[str], str]:
    """`(model, reason)` for the launcher's saved Board default (`board_dispatch_model`): the model a
    dispatch that names none posts, or `(None, why)` when the saved value cannot be used. The Board
    saves a provider-qualified value; a Claude tier is posted bare, as the chief types it, and every
    other provider is posted as saved, since the launcher validates it against its own catalog."""
    if saved in (None, ""):
        return None, "board-default-unset"
    provider, sep, name = saved.partition(":") if isinstance(saved, str) else ("", "", "")
    if sep and provider == "claude" and name in CLAUDE_MODELS:
        return name, ""
    if sep and provider in _PROVIDER_AGENTS and name:
        return saved, ""
    return None, f"board-default-unknown value={str(saved)[:40]!r}"


def _saved_board_default(base_url: str) -> Tuple[Optional[str], str]:
    """`board_default_model` of the value read from the launcher, or `(None, why)` when it is unreadable."""
    try:
        settings = launcher._request(base_url, "/api/board/chief/settings").get("settings")
    except (OSError, ValueError) as exc:
        return None, f"launcher-unreachable error={type(exc).__name__}"
    if not isinstance(settings, dict):
        return None, "launcher-settings-unreadable"
    return board_default_model(settings.get("board_dispatch_model"))


def default_effort(model: Optional[str], resolved: Optional[str], catalog: Optional[List[dict]]) -> Optional[str]:
    """The effort a Neon lane asks for when the dispatch names none: `xhigh`, only when the
    resolved family offers it (an unsupported effort is a 400, so it is left to the launcher)."""
    if (model or "").lower() not in AGY_FAMILIES or not resolved or not catalog:
        return None
    family = resolved.partition(":")[2]
    for entry in catalog:
        if entry.get("value") == family and AGY_DEFAULT_EFFORT in (entry.get("efforts") or ()):
            return AGY_DEFAULT_EFFORT
    return None


def effort_outcome(requested: Optional[str], result: dict) -> Optional[str]:
    """The `EFFORT=` line for a dispatch that asked for one, else None.
    Applied only when the launcher's response echoes the same effort: a
    launcher that ignores the field still spawns the lane at its persisted
    per-model effort, so silence is reported as not confirmed, never as applied."""
    if not requested:
        return None
    echoed = result.get("effort")
    if echoed == requested:
        return f"EFFORT={requested} applied=yes"
    reason = "launcher did not echo effort" if echoed is None else f"launcher reported {echoed}"
    return f"EFFORT={requested} applied=not-confirmed reason={reason}"


def load_dispatch_brief(path: str) -> str:
    """A `--brief-file`'s text, or ValueError naming why it can't be one.
    Checked before any board read, so a bad brief never spawns a lane that
    would then start on the bare issue alone."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"brief file unreadable: {path} ({exc.strerror or exc})") from exc
    if not text.strip():
        raise ValueError(f"brief file is empty: {path}")
    return text


def _owner_check_refusal(repo: str, number: int) -> Optional[str]:
    """Refuse a `needs-owner` issue; an unreadable one only prints its warning."""
    refusal, warning = rails.owner_check_refusal(repo, number, launcher.fetch_issue_state(repo, number))
    if warning is not None:
        print(f"WARNING={warning}")
    return refusal


def _chief_managed_sids() -> Tuple[Optional[Set[str]], str]:
    """`(sids, error)` from the chief-managed marks, with `chief_managed.read_marks`' error semantics."""
    rows, error = chief_managed.read_marks()
    return (None if rows is None else set(rows)), error


def _worker_cap_inputs(chief_settings: Dict[str, Any]) -> Tuple[int, Optional[Set[str]], str]:
    """`(cap, managed_sids, scope_error)` from the launcher's chief settings: the cap, the session
    ids the cap counts (`None` counts every live session), and why the scope is unconfirmed."""
    raw_cap = chief_settings.get("worker_cap")
    cap = rails.read_worker_cap(raw_cap)
    if cap is None:
        return rails.DEFAULT_WORKER_CAP, None, f"worker_cap {raw_cap!r} is not a whole number"
    scope, error = rails.resolve_cap_scope(chief_settings.get("worker_cap_scope"))
    if scope != "chief":
        return cap, None, error or ""
    managed_sids, error = _chief_managed_sids()
    return cap, managed_sids, error


def _unconfirmed_dispatch_reason(exc: Exception) -> Optional[str]:
    """Why a failed start POST left the spawn unconfirmed (`timeout`, `http-5xx`), or `None` when
    nothing spawned: a refused/unreachable connection or a 4xx the launcher rejected."""
    if isinstance(exc, urllib.error.HTTPError):
        # A 5xx does not prove nothing spawned: the launcher can answer 503 and still spawn the lane.
        return f"http-{exc.code}" if exc.code >= 500 else None
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    return "timeout" if isinstance(reason, TimeoutError) else None


def _unconfirmed_dispatch_text(repo: str, number: int, reason: str) -> str:
    return (
        f"DISPATCH=unconfirmed reason={reason} repo={repo} issue={number}\n"
        f"The launcher may still be spawning this lane, even after an error: the lane can "
        f"surface after a `sessions` read shows nothing. Poll `chief_ops.py sessions` "
        f"for up to a minute and do NOT dispatch again until it shows no {repo} "
        f"session; a retry before then double-spawns. A lane that appears was not marked "
        f"by this call: `chief_managed.py mark <sid> {repo} {number}`."
    )


def _plan_queue() -> Optional[List[Dict[str, Any]]]:
    """The plan's queue rows; None when the plan cannot be read."""
    try:
        return chief_plan.load(chief_plan.plan_file())["queue"]
    except (ValueError, OSError):
        return None


def _plan_weight(repo: str, number: int) -> Optional[str]:
    """The weight the plan row for `repo#number` carries; None when there is no row, no weight or no readable plan."""
    for row in _plan_queue() or []:
        if row["repo"].lower() == repo.lower() and row["ref"] == f"#{number}":
            return row.get("weight")
    return None


def _lane_weight(args: argparse.Namespace, brief: Optional[str]) -> Tuple[str, str]:
    """`(weight, source)`: the one given to dispatch, else the plan row's, else the default."""
    given = getattr(args, "weight", None)
    if given:
        return given, "given"
    planned = _plan_weight(args.repo, args.number)
    if planned:
        return planned, "plan"
    labels = [label.get("name") or "" for label in
              launcher.fetch_issue_state(args.repo, args.number).get("labels") or []]
    return admission.default_weight(args.repo, brief, labels), "default"


def admission_refusal(columns: Dict[str, Any], chief_lanes: List[str], managed_rows: Dict[str, Any],
                      managed_sids: Optional[Set[str]], settings: Dict[str, Any],
                      weight: Callable[[], Tuple[str, str]],
                      queue: Callable[[], Optional[List[Dict[str, Any]]]]) -> Tuple[Optional[str], Optional[str]]:
    """`admission.refusal` for one more lane beside the live ones. `dispatch` and `slots-idle` both
    ask here, so a row one would hold back is never counted as startable by the other."""
    lanes = rails.live_lanes(columns, chief_lanes, rails.caller_session_id(), managed_sids)
    return admission.refusal(len(lanes), weight, settings,
                             heavy_lanes=lambda: admission.heavy_lane_count(lanes, managed_rows, queue()))


def _dispatch_rail_refusal(args: argparse.Namespace,
                           brief: Optional[str] = None) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """`(refusal, hold_columns)` from the live Board and settings. `refusal` is why the rails refuse
    this dispatch (sessions unread or stale, cap scope, managed marks, repo, cap, yolo, owner check,
    admission), None to proceed. `hold_columns` is set at worker cap 0, where the start takes `owner_hold`."""
    board = launcher._request(args.base_url, "/api/board")
    unread = digest.source_unavailable(board, "live_sessions")
    if unread is not None:
        # An unread session list arrives as no live cards, which would count as 0 lanes and a free repo.
        return f"sessions not read: {unread}; live lanes and repo occupancy are unknown, retry", None
    stale = rails.stale_board_refusal(board)
    if stale is not None:
        return stale, None
    columns = board.get("columns") or {}
    settings = launcher._request(args.base_url, "/api/board/chief/settings").get("settings") or {}
    worker_cap, managed_sids, scope_error = _worker_cap_inputs(settings)
    if scope_error:
        # What the cap counts is unknown: refuse rather than count either way.
        return f"worker cap scope not confirmed: {scope_error}", None

    # A lane can leave its repo's folder, so occupancy needs the repo recorded at dispatch; an
    # unreadable record cannot be read as "the repo is free".
    managed_rows, managed_error = chief_managed.read_marks()
    if managed_rows is None:
        return f"chief-managed state not confirmed: {managed_error}", None

    self_sid = rails.caller_session_id()
    alive = rails.alive_worker_count(columns, exclude_sid=self_sid, managed_sids=managed_sids)
    chief_lanes = rails.chief_lanes_in_flight(columns, managed_rows, self_sid, state_rows.utc_now())
    refusal = rails.refuse_dispatch(
        args.repo,
        args.mode,
        rails.repo_occupancy(columns, exclude_sid=self_sid, managed=managed_rows),
        alive,
        worker_cap,
        args.yolo_confirmed,
        owner_asked=args.owner_asked,
        chief_lanes=chief_lanes,
    ) or _owner_check_refusal(args.repo, args.number)
    if refusal is None and worker_cap != 0:
        # A lane still spawning is not on the Board yet, so the in-flight marks count it too.
        refusal, weight_line = admission_refusal(columns, chief_lanes, managed_rows, managed_sids, settings,
                                                 lambda: _lane_weight(args, brief), _plan_queue)
        if weight_line:
            print(weight_line)
    return refusal, columns if worker_cap == 0 else None


def _dispatch_inputs(args: argparse.Namespace) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """`(brief, model, effort, refusal)`: the brief text, launcher-qualified model and effort to send, or
    why this dispatch must not start. All of it is checked before any board read, so a refusal never spawns."""
    brief = None
    if args.brief_file is not None:
        try:
            brief = brief_rules.with_plan_gate_stance(
                load_dispatch_brief(args.brief_file), bool(getattr(args, "plan_gate", False)))
        except ValueError as exc:
            return None, None, None, str(exc)

    model, effort = None, args.effort
    asked = args.model
    if asked:
        agent = catalog_agent(asked)
        catalog, catalog_error = launcher.fetch_model_catalog(args.base_url, agent) if agent else (None, "")
        try:
            model = resolve_dispatch_model(asked, catalog, catalog_error)
        except ValueError as exc:
            return None, None, None, str(exc)
        effort = effort or default_effort(asked, model, catalog)
    else:
        # `model` stays None on every fallback: the launcher then starts the lane on its own default.
        model, why = _saved_board_default(args.base_url)
        if model:
            print(f"MODEL_DEFAULT=board model={model}")
        else:
            print(f"MODEL_DEFAULT=launcher reason={why}")
        asked = model

    # A lane in an untrusted folder idles at a prompt nobody can answer.
    return brief, model, effort, folder_trust.dispatch_refusal(args.repo, asked)


def cmd_dispatch(args: argparse.Namespace) -> int:
    brief, model, effort, reason = _dispatch_inputs(args)
    if reason is not None:
        print(f"REFUSED={reason}")
        return 1

    # Taken before the occupancy read, so a second dispatch path cannot read this repo as free in the
    # time between that read and the lane appearing on the Board.
    ref = f"{args.repo}#{args.number}"
    token = uuid.uuid4().hex
    reason = repo_hold.take(args.repo, ref, token)
    if reason is not None:
        print(f"REFUSED={reason}")
        if repo_hold.is_busy_refusal(reason):
            print(f"{repo_hold.SKIP_LINE} repo={args.repo} issue={args.number}")
        return 1
    spawn_possible = False
    try:
        rc, sid, spawn_possible = _start_held(args, brief, model, effort, ref)
    finally:
        if not spawn_possible:
            repo_hold.release(args.repo, token)
    if spawn_possible:
        _settle_repo_hold(args, token, ref, sid)
    return rc


def _settle_repo_hold(args: argparse.Namespace, token: str, ref: str, sid: Optional[str]) -> None:
    """Keep the hold until the Board lists the new lane, then drop it; past the wait it runs out by age."""
    repo_hold.keep(args.repo, token, ref, sid)
    if sid is None:
        print(f"REPO_HOLD=kept reason=start-unconfirmed seconds={int(repo_hold.HOLD_SECONDS)}")
        return
    if repo_hold.await_listed(lambda: _board_lists(args.base_url, sid), clock=_wait_clock, sleep=_wait_sleep):
        repo_hold.release(args.repo, token)
        return
    print(f"REPO_HOLD=kept reason=lane-not-on-board-after-{int(repo_hold.LIST_WAIT_SECONDS)}s "
          f"seconds={int(repo_hold.HOLD_SECONDS)}")


def _board_lists(base_url: str, sid: str) -> Optional[bool]:
    """Whether the Board lists `sid` as a live lane; None when the Board could not be read."""
    try:
        board = launcher._request(base_url, "/api/board")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    return sid in rails.live_session_ids(board.get("columns") or {})


# The listing wait's clock and sleep, module attributes so a test drives them with a fake.
_wait_clock = time.monotonic
_wait_sleep = time.sleep


def _start_held(args: argparse.Namespace, brief: Optional[str], model: Optional[str], effort: Optional[str],
                ref: str) -> Tuple[int, Optional[str], bool]:
    """`(rc, sid, spawn_possible)` for a dispatch that holds its repo: the rails, the start POST and
    its report. `spawn_possible` is False only when no lane can have been started."""
    reason, hold_columns = _dispatch_rail_refusal(args, brief)
    if reason is not None:
        print(f"REFUSED={reason}")
        return 1, None, False

    running, jobs_error = launcher.fetch_running_fleet_jobs(args.base_url)
    reason = rails.fleet_job_refusal(running, jobs_error, rails.is_fleet_wide_brief(brief),
                                     args.allow_during_fleet_job)
    if reason is not None:
        print(f"REFUSED={reason}")
        return 1, None, False
    if running is None:
        print(f"WARNING=fleet-jobs-unknown reason={jobs_error}")
    for job_id in running or []:
        print(f"WARNING=fleet-job-running job={job_id}")

    body = {"repo": args.repo, "number": args.number, "mode": args.mode}
    if model:
        body["model"] = model
    if brief is not None:
        body["brief"] = brief
    if effort:
        body["effort"] = effort
    # The one lane cap 0 allows holds its slot from before the POST until the Board lists it.
    held = hold_columns is not None
    if held:
        reason = owner_hold.take(hold_columns, ref)
        if reason is not None:
            print(f"REFUSED={reason}")
            return 1, None, False
    try:
        result = launcher._request(args.base_url, "/api/board/issues/start", method="POST", body=body,
                                   timeout=DISPATCH_TIMEOUT)
    except (TimeoutError, urllib.error.URLError) as exc:
        unconfirmed = _unconfirmed_dispatch_reason(exc)
        if unconfirmed is None:
            if held:
                owner_hold.release()
            raise  # refused/unreachable/4xx: nothing was spawned, a plain failure
        if held:
            owner_hold.keep(ref, None)
        # The server may still be spawning -- never a refusal, never a blind retry.
        print(_unconfirmed_dispatch_text(args.repo, args.number, unconfirmed))
        return 1, None, True
    sid = (result.get("session") or {}).get("session_id")
    if held:
        owner_hold.keep(ref, str(sid) if sid else None)
    # One handle per dispatch, carried by every mailbox event the worker
    # writes, so a re-dispatch of the same issue is told apart.
    dispatch_id = uuid.uuid4().hex
    if sid:
        try:
            chief_managed.mark(str(sid), args.repo, args.number, dispatch_id=dispatch_id,
                               agent=lane_agent(model), model=model or "default",
                               weight=getattr(args, "weight", None))
        except OSError:
            pass  # best-effort -- a marking failure must never undo a real dispatch
    print(f"DISPATCHED session={sid} repo={args.repo} issue={args.number}")
    print(f"DISPATCH_ID={dispatch_id}")
    if result.get("launched"):
        print(f"LAUNCHED={result['launched']}")
    effort_line = effort_outcome(effort, result)
    if effort_line:
        print(effort_line)
    return 0, str(sid) if sid else None, True
