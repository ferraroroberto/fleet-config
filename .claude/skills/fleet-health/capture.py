"""Fleet hardware-health capture driver.

Discovers every machine from the local hub's own inventory, classifies each by
*probed capability* (never by name), starts a diagnostics capture on every
machine that can take one, polls them all to completion, and writes the raw
export + generated markdown report per machine into a dated run directory.

Machine discovery is dynamic: ids come from ``/admin/api/machines/status``, so a
new box enrolled in the hub appears here with zero edits to this file. Nothing
below matches on a machine id — routing is decided by what a machine *answers*.

Captures are strictly local to each hub (``local-llm-hub`` ``docs/diagnostics.md``:
"each host's hub owns its own sampler"), so a peer is driven through its own
``/admin`` endpoint at the ``ip`` the inventory returns for it. The inventory is
the only source for that: the hub's ``config/models.yaml`` does not carry them
(they live in a gitignored ``machines.local.yaml``), so parsing it leaves the block
empty, every peer classified ``no-address``, and the capture reaching only the host.

Stdlib only (urllib) — same reason as ``hooks/notify_send.py``: this must run
without a venv on any host.

Three verbs, because a tool call is capped well under a capture's length and the
chunk boundary has to be visible to the caller (a scheduled
headless run that backgrounds work and ends its turn exits 0 having done
nothing)::

    start     classify every machine, start every capture, persist run state
    poll      block for one bounded chunk, print progress, print DONE=yes|no
    collect   stop stragglers, fetch artefacts, emit the final manifest

Exit codes: 0 = ok · 2 = no run state (called out of order) ·
3 = inventory unreachable · 4 = no machine could be captured.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import enum
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skills" / "_lib"))
from fleet_core import runtime_files  # noqa: E402

# Pin stdout/stderr to UTF-8 at the entry point. Windows falls back to cp1252
# when stdout is piped or redirected, so a single non-latin-1 character in a
# hub-supplied reason (an arrow, an emoji) raises UnicodeEncodeError and exits
# 1 -- under capture only, never in a terminal, which is to say only in the
# scheduled run. The durable fix belongs here rather than in a PYTHONUTF8
# wrapper at the call site (global-CLAUDE.md, "Windows Python: UTF-8 stdout
# under capture").
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HUB = os.environ.get("FLEET_HEALTH_HUB", "http://127.0.0.1:8000")
HUB_PORT = int(os.environ.get("FLEET_HEALTH_HUB_PORT", "8000"))

# A weekly unattended run: one hour at 30 s ticks = 120 samples. Long enough to
# catch the idle-resident picture that matters (what is *always* loaded), short
# enough that the polling loop stays a handful of blocking chunks.
DEFAULT_DURATION_S = float(os.environ.get("FLEET_HEALTH_DURATION_S", "3600"))
DEFAULT_INTERVAL_S = float(os.environ.get("FLEET_HEALTH_INTERVAL_S", "30"))

# Never end a turn waiting on background work (a headless run is not resumed): the caller
# polls in blocking chunks no longer than this, so each tool call returns well
# inside its own timeout.
POLL_CHUNK_S = 540.0
POLL_EVERY_S = 15.0

# How long past a capture's own end an unanswerable status probe is tolerated
# before the machine is settled as "unconfirmed" (never as "finished").
UNKNOWN_GRACE_S = float(os.environ.get("FLEET_HEALTH_UNKNOWN_GRACE_S", "600"))

TIMEOUT_S = 10.0
REPORT_TIMEOUT_S = 60.0


# ---------------------------------------------------------------- http


def _get(url: str, timeout: float = TIMEOUT_S) -> tuple[int, bytes]:
    """GET a URL. Returns (status, body); never raises on an HTTP error code."""
    req = urllib.request.Request(url, method="GET")
    try:
        # security-exempt: the hub and fleet machine addresses come from the owner's FLEET_HEALTH_HUB and the hub's own machine list; LAN hosts are the destination, so the public-only door would refuse them
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (urllib.error.URLError, OSError, socket.timeout) as exc:
        return 0, str(exc).encode("utf-8", "replace")


def _post(url: str, payload: Optional[dict] = None,
          timeout: float = TIMEOUT_S) -> tuple[int, bytes]:
    """POST JSON. The hub only parses a body when Content-Type is set."""
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        # security-exempt: the hub and fleet machine addresses come from the owner's FLEET_HEALTH_HUB and the hub's own machine list; LAN hosts are the destination, so the public-only door would refuse them
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (urllib.error.URLError, OSError, socket.timeout) as exc:
        return 0, str(exc).encode("utf-8", "replace")


def _json(body: bytes) -> dict:
    try:
        parsed = json.loads(body.decode("utf-8", "replace") or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


# ---------------------------------------------------------------- discovery


def discover() -> list[dict]:
    """Every enrolled machine, straight from the hub inventory."""
    status, body = _get(f"{HUB}/admin/api/machines/status")
    if status != 200:
        return []
    machines = _json(body).get("machines")
    return machines if isinstance(machines, list) else []


def diagnostics_base(machine: dict) -> Optional[str]:
    """The ``/admin`` base to drive this machine's own hub, or None.

    Routing is by capability only: the host we run on is reachable on loopback;
    any peer is reachable at the ``ip`` its own inventory row carries. Whether
    that hub actually *serves* diagnostics is decided by probing, not assumed
    here, and a peer the inventory gives no address for resolves to no base
    rather than a guessed hostname.
    """
    if machine.get("is_host"):
        return HUB
    address = str(machine.get("ip") or "").strip()
    return f"http://{address}:{HUB_PORT}" if address else None


class Coverage(enum.StrEnum):
    """Whether a capture can start on one machine, and if not, why; `classify` is the only place that decides."""

    READY = "ready"
    DORMANT = "dormant"
    UNREACHABLE = "unreachable"
    NO_ADDRESS = "no-address"
    NO_DIAGNOSTICS = "no-diagnostics"
    NO_HUB = "no-hub"
    PROBE_FAILED = "probe-failed"


def classify(machine: dict) -> tuple[Coverage, str, Optional[str]]:
    """Return (status, reason, diagnostics_base).

    status is ``ready`` when a capture can be started, otherwise a
    not-covered status carrying a human reason. Every machine gets a verdict —
    silence is never an option.
    """
    if machine.get("dormant"):
        return Coverage.DORMANT, "machine is dormant — not powered for scheduled capture", None

    state = str(machine.get("state") or "")
    if state not in ("self", "up") or machine.get("reachable") is False:
        return Coverage.UNREACHABLE, f"machine did not answer the hub probe (state={state or 'unknown'})", None

    base = diagnostics_base(machine)
    if base is None:
        return (Coverage.NO_ADDRESS,
                "the hub inventory returned no LAN address for this machine, "
                "so its own hub cannot be dialled", None)

    status, _ = _get(f"{base}/admin/api/diagnostics/status", timeout=TIMEOUT_S)
    if status == 200:
        return Coverage.READY, "", base
    if status == 404:
        return (Coverage.NO_DIAGNOSTICS,
                f"hub at {base} answers but does not serve the diagnostics API (404) — "
                f"the peer is on an older build and needs a host sync", base)
    if status == 0:
        ssh = bool((machine.get("actions") or {}).get("ssh_terminal"))
        hint = (" — SSH-reachable, so it needs the portable sampler from "
                "local-llm-hub#316") if ssh else ""
        return Coverage.NO_HUB, f"no hub answering at {base}{hint}", base
    return Coverage.PROBE_FAILED, f"hub at {base} answered {status} on the diagnostics probe", base


# ---------------------------------------------------------------- capture


def start(base: str, duration_s: float, interval_s: float) -> tuple[bool, str]:
    """Start a capture. A 409 means a run is already in flight — adopt it."""
    status, body = _post(f"{base}/admin/api/diagnostics/start",
                         {"interval_s": interval_s, "duration_s": duration_s})
    if status == 200:
        run_id = str((_json(body).get("active") or {}).get("run_id") or "")
        return (True, run_id) if run_id else (False, "start returned no run_id")
    if status == 409:
        # "a capture is already running" is busy, not broken — attach to it.
        st, sbody = _get(f"{base}/admin/api/diagnostics/status")
        if st == 200:
            run_id = str((_json(sbody).get("active") or {}).get("run_id") or "")
            if run_id:
                return True, run_id
        return False, "a capture is already running but its run_id was not readable"
    detail = _json(body).get("detail") or body.decode("utf-8", "replace")[:200]
    return False, f"start failed ({status}): {detail}"


def poll_once(base: str) -> tuple[Optional[bool], int, str]:
    """(still_capturing, samples_written, last_error).

    ``still_capturing`` is tri-state: ``None`` means the probe could not
    establish the fact (a blip, a 5xx), which is not "finished" -- folding it
    into ``False`` ended the poll early and let ``collect`` stop a capture
    that was still running.
    """
    status, body = _get(f"{base}/admin/api/diagnostics/status")
    if status != 200:
        return None, 0, f"status probe failed ({status})"
    payload = _json(body)
    active = payload.get("active") or {}
    return (bool(payload.get("capturing")),
            int(active.get("samples_written") or 0),
            str(active.get("last_error") or ""))


def _capturing_word(capturing: Optional[bool]) -> str:
    """``true`` / ``false`` / ``unknown`` -- an unanswered probe is its own word."""
    return "unknown" if capturing is None else str(capturing).lower()


def poll_chunk(targets: dict[str, str], chunk_s: float) -> dict[str, dict]:
    """Block up to ``chunk_s`` polling every target; report per-machine progress.

    Synchronous by construction. A scheduled headless run that backgrounds this
    and ends its turn exits 0 having done nothing.
    """
    deadline = time.monotonic() + chunk_s
    # ``capturing`` is True / None (unknown) / False; only False is settled.
    progress: dict[str, dict] = {
        mid: {"capturing": True, "samples": 0, "error": ""} for mid in targets}
    while time.monotonic() < deadline:
        if all(p["capturing"] is False for p in progress.values()):
            break
        for mid, base in targets.items():
            if progress[mid]["capturing"] is False:
                continue
            capturing, samples, err = poll_once(base)
            # A finished run reports active=null, so samples_written reads 0.
            # Keep the high-water mark or the tail of every run looks empty.
            progress[mid] = {
                "capturing": capturing,
                "samples": max(samples, progress[mid]["samples"]),
                "error": err or progress[mid]["error"],
            }
            print(f"  · {mid}: samples={progress[mid]['samples']} "
                  f"capturing={_capturing_word(capturing)}",
                  file=sys.stderr, flush=True)
        if all(p["capturing"] is False for p in progress.values()):
            break
        time.sleep(POLL_EVERY_S)
    return progress


# ---------------------------------------------------------------- artefacts


def fetch_artefacts(base: str, run_id: str, out_dir: Path, mid: str) -> dict[str, str]:
    """Evaluate the run, then save its markdown report, json export, and drift."""
    files: dict[str, str] = {}
    # Re-evaluate so the verdict reflects the rules file as it stands today.
    _post(f"{base}/admin/api/diagnostics/runs/{run_id}/evaluate",
          timeout=REPORT_TIMEOUT_S)

    status, body = _get(f"{base}/admin/api/diagnostics/runs/{run_id}/report",
                        timeout=REPORT_TIMEOUT_S)
    if status == 200:
        path = out_dir / f"{mid}.md"
        runtime_files.save_bytes(path, body)
        files["report"] = str(path)

    status, body = _get(f"{base}/admin/api/diagnostics/runs/{run_id}/export",
                        timeout=REPORT_TIMEOUT_S)
    if status == 200:
        path = out_dir / f"{mid}.json"
        runtime_files.save_bytes(path, body)
        files["export"] = str(path)

    status, body = _get(f"{base}/admin/api/diagnostics/runs/{run_id}/drift",
                        timeout=REPORT_TIMEOUT_S)
    if status == 200:
        path = out_dir / f"{mid}.drift.json"
        runtime_files.save_bytes(path, body)
        files["drift"] = str(path)

    return files


def run_summary(base: str, run_id: str) -> tuple[str, int]:
    """(verdict level, sample count) for a finished run."""
    status, body = _get(f"{base}/admin/api/diagnostics/runs/{run_id}",
                        timeout=REPORT_TIMEOUT_S)
    if status != 200:
        return "unknown", 0
    payload = _json(body)
    verdict = str((payload.get("verdict") or {}).get("level") or "unknown")
    samples = int((payload.get("run") or {}).get("sample_count") or 0)
    return verdict, samples


# ---------------------------------------------------------------- main


def emit(mid: str, status: str, reason: str = "", **extra: Any) -> None:
    """One manifest line per machine — the stdout handoff the SKILL.md reads."""
    parts = [f"MACHINE={mid}", f"status={status}"]
    for key, value in extra.items():
        if value:
            parts.append(f"{key}={value}")
    if reason:
        parts.append(f"reason={reason}")
    print("|".join(parts), flush=True)


STATE_NAME = ".run-state.json"
ACTIVE_NAME = ".active-run.json"

# A capture is an hour long and starts at 23:30, so its marker is current on
# the run's own date and on the next one -- never longer. Past that the marker
# belongs to a *previous* run, and following it would let a `collect` whose
# `start` never ran re-publish last week's capture as this week's entry: the
# one failure mode that makes the ledger lie (SKILL.md). An expired marker is
# ignored, so the caller gets the honest "no run state" exit 2 instead.
ACTIVE_MAX_AGE_DAYS = 1


def state_path(out_dir: Path) -> Path:
    return out_dir / STATE_NAME


def active_path(root: Path) -> Path:
    """Where `start` records which run the later verbs belong to.

    It has to live at the ledger root rather than in the run directory: a
    later verb cannot open the run's own state file without first knowing the
    run date, which is the very thing that must not be re-derived.
    """
    return root / ACTIVE_NAME


def mark_active_run(root: Path, run_date: str, out_dir: Path) -> None:
    """Persist the run date `start` resolved, so nothing recomputes it."""
    runtime_files.make_dirs(root, parents=True, exist_ok=True)
    runtime_files.save_text(active_path(root),
        json.dumps({"run_date": run_date, "out_dir": str(out_dir)}, indent=2),
        encoding="utf-8")


def is_current_run(run_date: str, today: Optional[_dt.date] = None) -> bool:
    """Is a marker's run date recent enough to still be this run's?

    Rejects an unparseable date, a run older than ``ACTIVE_MAX_AGE_DAYS``, and
    a future-dated one -- none of those can be the run in flight, and guessing
    is worse than reporting no run state.
    """
    try:
        marked = _dt.date.fromisoformat(run_date)
    except (TypeError, ValueError):
        return False
    return 0 <= ((today or _dt.date.today()) - marked).days <= ACTIVE_MAX_AGE_DAYS


def load_active_run(root: Path) -> dict:
    """The run `start` recorded, or ``{}`` if there is no current one."""
    path = active_path(root)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return payload if is_current_run(str(payload.get("run_date") or "")) else {}


def load_state(out_dir: Path) -> dict:
    path = state_path(out_dir)
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}


def save_state(out_dir: Path, state: dict) -> None:
    runtime_files.make_dirs(out_dir, parents=True, exist_ok=True)
    runtime_files.save_text(state_path(out_dir), json.dumps(state, indent=2), encoding="utf-8")


def print_header(root: Path, out_dir: Path, run_date: str) -> None:
    print(f"LEDGER_ROOT={root}")
    print(f"LEDGER={root / 'fleet-health.md'}")
    print(f"OUT_DIR={out_dir}")
    print(f"RUN_DATE={run_date}")


def resolve_dirs(args, follow_active: bool = False) -> tuple[Path, Path, str]:
    """Return (ledger root, run directory, run date) for this invocation.

    The run date is a property of the *run*, not of the moment a verb happens
    to be called. `start` resolves it once from the clock and records it;
    `poll` and `collect` pass ``follow_active=True`` and read it back. The job
    is scheduled at 23:30 and polls for well over an hour, so a date
    re-derived per invocation splits one run across two directories and hands
    the ledger append a third answer -- which it did on three consecutive
    runs, reproducing live at 00:07. An explicit
    ``--date``/``--out-dir`` still wins, so a rerun stays targetable by hand.

    The marker carries the run directory as well as the date, so a ``start``
    given a custom ``--out-dir`` does not need it repeated on the later verbs
    either.
    """
    root = Path(args.ledger_root or (Path.home() / ".claude" / "fleet-health"))
    active = load_active_run(root) if follow_active and not args.date else {}
    run_date = (args.date or str(active.get("run_date") or "")
                or _dt.date.today().isoformat())
    marked_dir = str(active.get("out_dir") or "")
    if args.out_dir:
        out_dir = Path(args.out_dir)
    elif marked_dir:
        out_dir = Path(marked_dir)
    else:
        out_dir = root / "runs" / run_date
    return root, out_dir, run_date


def cmd_start(args) -> int:
    """Classify every machine, start every capture, persist the run state."""
    root, out_dir, run_date = resolve_dirs(args)

    machines = discover()
    if not machines:
        print(f"inventory unreachable at {HUB}/admin/api/machines/status", file=sys.stderr)
        return 3

    print_header(root, out_dir, run_date)
    print(f"MACHINE_COUNT={len(machines)}")

    targets: dict[str, str] = {}
    skipped: list[dict] = []
    for machine in machines:
        mid = str(machine.get("id") or "?")
        status, reason, base = classify(machine)
        if status == Coverage.READY and base:
            targets[mid] = base
        else:
            skipped.append({"id": mid, "detail": status, "reason": reason})
            emit(mid, "not-covered", reason, detail=status)

    if args.discover_only:
        for mid, base in targets.items():
            emit(mid, "ready", base=base)
        return 0 if targets else 4

    runs: dict[str, str] = {}
    for mid, base in list(targets.items()):
        ok, result = start(base, args.duration_s, args.interval_s)
        if ok:
            runs[mid] = result
            emit(mid, "started", "", run_id=result, base=base)
        else:
            targets.pop(mid, None)
            skipped.append({"id": mid, "detail": "start-failed", "reason": result})
            emit(mid, "not-covered", result, detail="start-failed")

    save_state(out_dir, {
        "run_date": run_date,
        "ledger_root": str(root),
        "out_dir": str(out_dir),
        "duration_s": args.duration_s,
        "interval_s": args.interval_s,
        "started_at": time.time(),
        "targets": targets,
        "runs": runs,
        "skipped": skipped,
    })
    mark_active_run(root, run_date, out_dir)

    print(f"STARTED={len(runs)}")
    print(f"NOT_COVERED={len(skipped)}")
    if not runs:
        print("no machine could be captured this run", file=sys.stderr)
        return 4
    # Tell the caller roughly how many poll calls to expect.
    chunks = max(1, int(args.duration_s // POLL_CHUNK_S) + 1)
    print(f"POLL_CHUNKS_EXPECTED={chunks}")
    print("DONE=no")
    return 0


def cmd_poll(args) -> int:
    """Block for one bounded chunk, then return so the turn stays alive.

    Deliberately one chunk per invocation: a tool call is capped well under an
    hour, so the skill polls by calling this repeatedly. Each call is fully
    synchronous — nothing is ever left running in the background.
    """
    _root, out_dir, _run_date = resolve_dirs(args, follow_active=True)
    state = load_state(out_dir)
    if not state:
        print(f"no run state at {state_path(out_dir)} — run `start` first", file=sys.stderr)
        return 2

    targets: dict[str, str] = state.get("targets") or {}
    runs: dict[str, str] = state.get("runs") or {}
    pending = {mid: targets[mid] for mid in runs if mid in targets}
    if not pending:
        print("DONE=yes")
        return 0

    progress = poll_chunk(pending, min(args.chunk_s, POLL_CHUNK_S))

    # Carry the sample high-water across poll calls. A machine that finished in
    # an earlier chunk reports active=null (samples 0) forever after, which
    # would otherwise read as a failed capture in the scheduled job's log.
    seen: dict[str, int] = dict(state.get("samples") or {})
    for mid, info in progress.items():
        seen[mid] = max(int(info["samples"]), int(seen.get(mid, 0)))
        emit(mid, "progress", info["error"], samples=seen[mid],
             capturing=_capturing_word(info["capturing"]))
    state["samples"] = seen
    save_state(out_dir, state)

    still = [mid for mid, info in progress.items() if info["capturing"] is True]
    unknown = [mid for mid, info in progress.items() if info["capturing"] is None]
    # An unanswered probe keeps its machine pending until the capture's own
    # deadline (start + duration) plus a grace; only then is it settled -- as
    # "unconfirmed", never as finished. A state with no ``started_at`` predates
    # this and settles at once rather than polling forever.
    give_up_at = (float(state.get("started_at") or 0)
                  + float(state.get("duration_s") or 0) + UNKNOWN_GRACE_S)
    if unknown and time.time() > give_up_at:
        for mid in unknown:
            emit(mid, "unconfirmed",
                 "status probe never answered before the capture deadline; "
                 "completion not confirmed", samples=seen[mid])
        print(f"UNCONFIRMED={','.join(unknown)}")
        unknown = []
    waiting = still + unknown
    print(f"DONE={'no' if waiting else 'yes'}")
    if waiting:
        print(f"STILL_CAPTURING={','.join(waiting)}")
    return 0


def cmd_collect(args) -> int:
    """Stop anything still running, fetch every artefact, emit the manifest."""
    root, out_dir, run_date = resolve_dirs(args, follow_active=True)
    state = load_state(out_dir)
    if not state:
        print(f"no run state at {state_path(out_dir)} — run `start` first", file=sys.stderr)
        return 2

    targets: dict[str, str] = state.get("targets") or {}
    runs: dict[str, str] = state.get("runs") or {}
    skipped: list[dict] = state.get("skipped") or []

    print_header(root, out_dir, run_date)
    for entry in skipped:
        emit(str(entry.get("id") or "?"), "not-covered",
             str(entry.get("reason") or ""), detail=str(entry.get("detail") or ""))

    captured = 0
    for mid, run_id in runs.items():
        base = targets.get(mid)
        if not base:
            continue
        capturing, _, _ = poll_once(base)
        if capturing:
            # Past its deadline and still going: stop it so the run is readable.
            _post(f"{base}/admin/api/diagnostics/stop")
        elif capturing is None:
            # Could not establish whether it is running: never cut a capture
            # short on a guess. Fetch what the hub will give and say so.
            emit(mid, "unconfirmed",
                 "final status probe failed; capture not stopped", run_id=run_id)
        files = fetch_artefacts(base, run_id, out_dir, mid)
        if not files:
            emit(mid, "not-covered", "capture completed but no artefacts could be fetched",
                 detail="artefacts-missing", run_id=run_id)
            continue
        captured += 1
        verdict, samples = run_summary(base, run_id)
        emit(mid, "captured", "", run_id=run_id, verdict=verdict, samples=samples,
             report=files.get("report", ""), export=files.get("export", ""),
             drift=files.get("drift", ""))

    print(f"CAPTURED={captured}")
    print(f"NOT_COVERED={len(skipped)}")
    return 0 if captured else 4


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fleet hardware-health capture driver")
    parser.add_argument("--out-dir", default=None,
                        help="run directory (default: a dated dir under the ledger root)")
    parser.add_argument("--ledger-root", default=None,
                        help="ledger root (default ~/.claude/fleet-health)")
    parser.add_argument("--date", default=None,
                        help="run date YYYY-MM-DD (default: the clock on `start`, "
                             "then the date `start` recorded) — only needed to "
                             "re-target an old run")
    sub = parser.add_subparsers(dest="cmd", required=True)

    start_cmd = sub.add_parser("start", help="classify machines and start every capture")
    start_cmd.add_argument("--duration-s", type=float, default=DEFAULT_DURATION_S,
                           help="capture length per machine (default %(default)s)")
    start_cmd.add_argument("--interval-s", type=float, default=DEFAULT_INTERVAL_S,
                           help="sample interval (default %(default)s)")
    start_cmd.add_argument("--discover-only", action="store_true",
                           help="classify machines and exit without capturing")

    poll_cmd = sub.add_parser("poll", help="block for one bounded chunk, then return")
    poll_cmd.add_argument("--chunk-s", type=float, default=POLL_CHUNK_S,
                          help="max seconds to block (capped at %(default)s)")

    sub.add_parser("collect", help="fetch artefacts and emit the final manifest")

    args = parser.parse_args(argv)
    if args.cmd == "start":
        return cmd_start(args)
    if args.cmd == "poll":
        return cmd_poll(args)
    return cmd_collect(args)


if __name__ == "__main__":
    sys.exit(main())
