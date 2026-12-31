"""Gate evidence bound to a working-tree content hash.

Why this exists
----------------
`/issue-finish` skipped the remote CI wait on the phrase "green this session":
the model's recollection that a gate or e2e run passed earlier. Nothing tied
that pass to the content about to merge, and the finish flow itself edits the
tree after the gate (design-drift fix commits, e2e suite upkeep). This helper
runs the gate, binds its exit code to a hash of the whole working tree, and
answers later whether that result still describes the tree.

Subcommands
-----------
  run --label <L> [--repo <path>] -- <command argv...>
        Hashes the tree, runs the command itself (inheriting stdout/stderr,
        so the exit code is observed rather than reported), hashes again, and
        records ``{cmd, cmd_sha256, exit, wtree, utc}`` for ``L`` only when
        both hashes agree. A tree that changed mid-run, or a hash that could
        not be computed, drops any earlier record for ``L`` -- never leaves a
        stale pass behind. Exits with the command's own exit code; the last
        stdout line is ``EVIDENCE=recorded ...`` or ``EVIDENCE=not_recorded
        reason=...``. The command's stdout passes through unchanged and is read
        for the probe fake ratchet's ``MAC_NIGHTLY: unverified (...)`` line.

        While it runs, ``gate-inflight/<pid>.json`` in the hooks-state folder marks the gate, with its ``phase``
        (``cheap``, then ``queued``). The command gets that
        file's path in ``FLEET_GATE_STAGE_FILE``, so a runner can add its current stage (``fleet_core/gate_stage.py``).

        With the launcher's "Run gates on other machines" setting on, a run labelled
        ``gate`` in a repo that opted in may run on a gate host instead of here
        (``gate_remote/route.py``); the record then names the host in ``where`` and lists
        what it did not run. Anything the host does not settle runs here.

        A run labelled ``gate`` first passes the cheap checks (``gate_cheap/checks.py``): changed files compile
        and the repo's fast ratchets are clean. One that fails ends the run there, with no slot taken and no host
        asked; the record keeps it as an ``early_stop``, never a pass. ``--no-cheap`` goes straight to the queue.

        A run labelled ``gate`` is refused, before any of that, on a tree its last full run already judged with
        the same command, pass or fail: nothing runs, the record stays, the exit is ``REFUSED_EXIT`` (6) and the
        last line is ``EVIDENCE=refused ...``. ``--flake-check`` marks a rerun that is meant to repeat the same tree. A run
        narrowed by ``FLEET_GATE_ONLY`` is refused under this label too, because its pass would stand for the whole gate.

        A local run then queues for a gate slot (``port_sampler/guard.py``), so lanes gating
        together do not use up the machine's TCP ports. The wait, bounded, and its
        ``PORT_GUARD=...`` outcome are reported on stderr and never change the result.

        With ``--units`` (implied when the command runs ``run_acceptance.py``) the
        gate also reports each unit's outcome and seconds, and every process spawn
        is counted; one ledger row per unit per run is appended to
        ``<hooks state>/gate-unit-ledger.jsonl`` (see ``unit_history/ledger.py``).

        A unit that ran only part of its checks is listed under ``partly_run`` in the record; the line gains
        ``partly_run=<n>`` and ``check`` names them beside FRESH.

        A units gate that stops after its fast tier leaves its reason in the file ``FLEET_GATE_EARLY_STOP``
        names. That run is a failure whatever the command exited with: ``early_stop`` is kept in the
        record, the line gains ``result=failed,early_stop`` and ``check`` never answers FRESH for it.

        With ``--timeout-s <S>`` a command still running after ``S`` seconds has its
        whole process tree ended and the run exits ``TIMED_OUT_EXIT`` (124), so a
        caller can tell a run that never finished from a pass or a plain fail.

  mac-nightly [--label <L>] [--repo <path>]
        What the recorded run of ``L`` says about the Mac nightly, never folded
        into the gate's result: ``MAC_NIGHTLY=unverified`` then the line a
        finish report and PR body carry (exit 0), ``MAC_NIGHTLY=none`` (claim
        nothing, exit 0) or ``MAC_NIGHTLY=unknown`` (exit 2). There is no
        "verified": only a Mac run could say that.

  check --label <L> [--repo <path>] [--expect-cmd "<command>"]
        Prints exactly one of:
          FRESH     a recorded exit-0 run of ``L`` matches the current tree (exit 0)
          STALE     one exists, but the tree changed since (exit 1)
          MISSING   no recorded passing run (an early stop is a failed one), or ``--expect-cmd`` differs (exit 1)
          UNKNOWN   the tree hash could not be computed (exit 2)
        STALE names the changed paths on stderr.

  history --since <YYYY-MM-DD> [--root <folder of the fleet's repos>]
        Gate runs per host, each host's median time, and the merges whose tree a gate on that host
        passed. A run with no host recorded is ``unknown``, a merge with no matching run ``unmatched``.

  check-red [--label red] [--repo <path>]
        Did the recorded run of ``L`` FAIL on a tree other than the current one (a bug fix's test seen red
        before the fix)? Prints exactly one of RED (exit 0), NOT_RED (the record passed or
        never started), SAME_TREE, MISSING (exit 1) or UNKNOWN (exit 2).

Tree hash = the content of the whole working tree, untracked-but-not-ignored
files included, without touching the real index: copy the index (resolved via
``rev-parse --git-path index``, so a linked worktree works) to a temp file,
point ``GIT_INDEX_FILE`` at it, ``git add -A``, ``git write-tree``, delete the
copy (mtime kept, see the comment in ``tree_hash``). Committing identical content therefore stays FRESH; any edit or new
untracked file goes STALE. Evidence lives at ``rev-parse --git-path
gate-evidence.json``, outside the working tree (writing it must not change
the hash it records) and per worktree. Ignored files (``.env``, ``.venv``)
stay out because nothing here ever passes ``-f``.

stdlib only. Pure-ish logic is exercised end to end against temp repos in
``tests/e2e/test_gate_evidence.py``.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate_workers  # noqa: E402
from fleet_core import (
    fleet_dirs,  # noqa: E402
    fleet_toml,  # noqa: E402
    gate_stage,  # noqa: E402
    hooks_state,  # noqa: E402
    runtime_files,  # noqa: E402
)
from fleet_core.process_tree import end_tree  # noqa: E402
from fleet_core.state_rows import pid_state  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from gate_cheap import checks as cheap_checks  # noqa: E402
from gate_remote import history as gate_history  # noqa: E402
from gate_remote import route as gate_route  # noqa: E402
from gate_remote import settings as gate_settings  # noqa: E402
from git_run import run_git  # noqa: E402
from lane_log import store as lane_store  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402
from port_sampler import guard as port_guard  # noqa: E402
from unit_history import ledger as unit_ledger  # noqa: E402

EVIDENCE_NAME = "gate-evidence.json"
# The lane log's label for a gate the cheap checks stopped: seconds long, so it stays out of the gate's own times.
CHEAP_LABEL = "gate-cheap"
# A marker per running gate under the hooks-state dir, so a lane never compacts
# mid-gate. `hooks/lane_compact` reads the same folder (tree boundary: its own
# spelling, held together by the acceptance suite).
GATE_INFLIGHT_DIRNAME = "gate-inflight"

# `git add -A` over a huge untracked tree must not hang a finish: past this it
# reports UNKNOWN, which consumers treat like STALE (re-run / watch CI).
HASH_TIMEOUT_SECONDS = 120

# Evidence key beside a label's record: what the run's output said about the Mac nightly.
MAC_SUFFIX = ".mac_nightly"
# The gate's stdout closes with the gate; past this a process it left behind is holding the pipe open.
DRAIN_TIMEOUT_SECONDS = 10
# A gate that prints without newlines must not grow the scan buffer without bound.
SCAN_BUFFER_BYTES = 65536
# `run --timeout-s`: the exit a gate ended at its ceiling reports, the `timeout` tool's convention.
TIMED_OUT_EXIT = 124
# `run --label gate` that was refused: nothing ran, so neither a pass nor a red gate.
REFUSED_EXIT = 6
# Exits that say nothing about the tree: the box lock stayed busy (or a ratchet was not confirmed), the run timed out,
# the command never started. From SIGNAL_EXIT up, or below 0, the process was ended from outside.
NO_VERDICT_EXITS = (3, TIMED_OUT_EXIT, 127)
SIGNAL_EXIT = 128
# `check` names this many of the tests a gate host left out; the record holds them all.
NOT_RUN_SHOWN = 20
_MAC_LINE_RE = re.compile(r"^\s*MAC_NIGHTLY:\s*unverified\s*\((?P<detail>.*)\)\s*$")
_MAC_PATHS_RE = re.compile(r"probe module\(s\)\s+(?P<paths>[^;]+)")


def _cmd_text(argv: List[str]) -> str:
    return " ".join(argv).strip()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def git_path(repo: Path, name: str) -> Optional[Path]:
    """``rev-parse --git-path <name>`` resolved to an absolute path, or ``None``."""
    try:
        res = run_git(["-C", str(repo), "rev-parse", "--git-path", name], timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0 or not res.stdout.strip():
        return None
    path = Path(res.stdout.strip())
    return path if path.is_absolute() else repo / path


def tree_hash(repo: Path) -> Tuple[Optional[str], str]:
    """``(tree_sha, "")`` for the whole working tree, or ``(None, reason)``."""
    index = git_path(repo, "index")
    if index is None:
        return None, "not a git working tree"
    fd, tmp_name = tempfile.mkstemp(prefix="gate_evidence_index_")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        if index.exists():
            # copy2, not copyfile: git decides an entry is "racily clean" (its content must be re-read, its stat
            # cannot be trusted) by comparing the entry's mtime to the INDEX FILE's mtime, at one-second
            # resolution on Git for Windows. A copy stamped "now" erases that, so a same-size rewrite in the
            # same second as the last index write read as unchanged and FRESH.
            runtime_files.copy_with_metadata(index, tmp)
        else:
            tmp.unlink()  # a fresh repo has no index yet; git creates the temp one
        env = {"GIT_INDEX_FILE": str(tmp)}
        try:
            added = run_git(["-C", str(repo), "add", "-A"], timeout=HASH_TIMEOUT_SECONDS, extra_env=env)
            if added.returncode != 0:
                return None, "git add -A failed: " + (added.stderr.strip().splitlines() or ["?"])[0][:200]
            tree = run_git(["-C", str(repo), "write-tree"], timeout=HASH_TIMEOUT_SECONDS, extra_env=env)
        except subprocess.TimeoutExpired:
            return None, f"hashing the tree took over {HASH_TIMEOUT_SECONDS}s"
        except (OSError, subprocess.SubprocessError) as exc:
            return None, f"git failed: {type(exc).__name__}"
        if tree.returncode != 0 or not tree.stdout.strip():
            return None, "git write-tree failed: " + (tree.stderr.strip().splitlines() or ["?"])[0][:200]
        return tree.stdout.strip(), ""
    finally:
        for leftover in (tmp, Path(str(tmp) + ".lock")):
            try:
                leftover.unlink()
            except OSError:
                pass


def changed_paths(repo: Path, old: str, new: str, limit: int = 10) -> List[str]:
    """Paths that differ between two tree objects (best-effort, capped)."""
    try:
        res = run_git(["-C", str(repo), "diff-tree", "-r", "--name-only", old, new], timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    paths = [p for p in res.stdout.splitlines() if p.strip()] if res.returncode == 0 else []
    return paths[:limit] + ([f"… {len(paths) - limit} more"] if len(paths) > limit else [])


def _load(path: Path) -> Dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _store(path: Path, data: Dict[str, dict]) -> None:
    hooks_state.atomic_write_text(path, json.dumps(data, indent=2))


def _handle(stream) -> Optional[int]:
    """The OS file descriptor behind ``stream``, or ``None`` (a StringIO)."""
    try:
        return stream.fileno()
    except (AttributeError, OSError, ValueError):
        return None


def _inflight_dir() -> Path:
    return hooks_state.state_dir() / GATE_INFLIGHT_DIRNAME


def _marker_path() -> Path:
    """This process's in-flight marker."""
    return _inflight_dir() / f"{os.getpid()}.json"


@contextlib.contextmanager
def inflight_marker(repo: Path, label: str) -> Iterator[None]:
    """Keep ``gate-inflight/<pid>.json`` for the gate's lifetime; never fails the gate."""
    path: Optional[Path] = _marker_path()
    body = {"pid": os.getpid(), "repo": str(repo), "label": label,
            "started": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    try:
        runtime_files.make_dirs(path.parent, parents=True, exist_ok=True)
        # A hard-killed gate never reaches its `finally`; reap markers whose pid
        # is confirmed gone so a reused pid cannot revive one.
        for stale in path.parent.glob("*.json"):
            if stale.stem.isdigit() and pid_state(int(stale.stem)) is False:
                with contextlib.suppress(OSError):
                    stale.unlink()
        hooks_state.atomic_write_text(path, json.dumps(body))
    except OSError:
        path = None
    try:
        yield
    finally:
        if path is not None:
            with contextlib.suppress(OSError):
                path.unlink()


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)).rstrip("\\/")


def gate_in_flight(cwd: Path) -> Optional[bool]:
    """Is a gate running for the tree holding ``cwd``? ``None`` when that can't be told."""
    try:
        entries = list(_inflight_dir().glob("*.json"))
    except OSError:
        return None
    here = _norm(str(cwd))
    for entry in entries:
        try:
            row = json.loads(entry.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue  # the gate finished between the listing and the read
        except (OSError, ValueError):
            return None
        if not isinstance(row, dict):
            return None
        repo, pid = _norm(str(row.get("repo") or "")), row.get("pid")
        if not row.get("repo") or not (here == repo or here.startswith(repo + os.sep)):
            continue
        if isinstance(pid, int) and not isinstance(pid, bool) and pid_state(pid) is False:
            continue  # a gate that died without removing its marker
        return True
    return False


def mac_nightly_paths(text: str) -> List[str]:
    """Probe modules named by the ``MAC_NIGHTLY: unverified (...)`` lines in ``text``; empty when there is none.

    A line worded some other way keeps its whole parenthetical, so a reworded ratchet is never read as silence.
    """
    found: List[str] = []
    for line in text.splitlines():
        match = _MAC_LINE_RE.match(line)
        if not match:
            continue
        named = _MAC_PATHS_RE.search(match["detail"])
        for part in named["paths"].split(",") if named else [match["detail"]]:
            if part.strip() and part.strip() not in found:
                found.append(part.strip())
    return found


def mac_nightly_line(paths: List[str]) -> str:
    """The one line a finish report and PR body carry for an unverified Mac nightly."""
    return f"**Mac nightly:** unverified ({', '.join(paths)})"


def _forward(chunk: bytes) -> None:
    """Pass the gate's output on; a closed or full parent stream never stops the draining."""
    with contextlib.suppress(OSError, ValueError):
        raw = getattr(sys.stdout, "buffer", None)
        if raw is not None:
            raw.write(chunk)
        else:
            sys.stdout.write(chunk.decode("utf-8", errors="replace"))
        sys.stdout.flush()


def _collect(raw: bytes, found: List[str]) -> None:
    found.extend(p for p in mac_nightly_paths(raw.decode("utf-8", errors="replace")) if p not in found)


def _pump(stream, found: List[str], abandoned: threading.Event) -> None:
    """Forward ``stream`` as it arrives, collecting probe paths from each whole line."""
    pending = b""
    while True:
        try:
            chunk = stream.read1(SCAN_BUFFER_BYTES)
        except (OSError, ValueError):
            break
        if not chunk or abandoned.is_set():
            break
        _forward(chunk)
        whole, newline, pending = (pending + chunk).rpartition(b"\n")
        pending = pending[-SCAN_BUFFER_BYTES:]
        if newline:
            _collect(whole, found)
    _collect(pending, found)


def _run_gate(argv: List[str], repo: Path, env: Optional[Dict[str, str]],
              timeout_s: Optional[float] = None) -> Tuple[int, List[str], bool]:
    """Run the gate: ``(exit code, probe paths its stdout named, whether that stdout was read to its end)``.

    With ``timeout_s``, a gate still running past it has its process tree ended and reports
    ``TIMED_OUT_EXIT``: a run that never finished, never read as a pass or a plain fail."""
    found: List[str] = []
    # Explicit handles: with CREATE_NO_WINDOW and none passed, a console
    # child loses the inherited stderr and the gate's own FAIL lines vanish
    # while its exit code still arrives.
    # subprocess-timeout-exempt: foreground runner for the caller's gate, whose length is the caller's to set
    proc = subprocess.Popen(argv, cwd=str(repo), creationflags=NO_WINDOW,
                            stdout=subprocess.PIPE, stderr=_handle(sys.stderr), env=env)
    abandoned = threading.Event()
    pump = threading.Thread(target=_pump, args=(proc.stdout, found, abandoned), daemon=True)
    pump.start()
    try:
        code = proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        print(f"gate_evidence: no end after {timeout_s:g} s, ending the gate's process tree", file=sys.stderr)
        why = end_tree(proc)
        if why:
            print(f"gate_evidence: the gate's process tree may still be running: {why}", file=sys.stderr)
        code = TIMED_OUT_EXIT
    except BaseException:
        proc.kill()
        raise
    pump.join(DRAIN_TIMEOUT_SECONDS)
    complete = not pump.is_alive()
    if complete:
        proc.stdout.close()
    else:
        # Closing a pipe the thread is blocked reading would block too: leave it to the daemon thread.
        abandoned.set()
    return code, list(found), complete


def _note(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _wants_units(argv: List[str]) -> bool:
    return any(Path(part).name == "run_acceptance.py" for part in argv)


def run(repo: Path, label: str, argv: List[str], units: bool = False,
        timeout_s: Optional[float] = None, cheap: bool = True, flake_check: bool = False) -> Tuple[int, str]:
    """Run ``argv`` in ``repo`` once a slot is free, or its gate on a host; ``(exit_code, EVIDENCE=... line)``.

    With ``cheap``, a repo's gate queues only after the cheap checks let it. ``flake_check`` lets it repeat a tree
    that was already judged."""
    if label == gate_route.GATE_LABEL and not port_guard.nested():
        refused = _refusal(repo, label, argv, flake_check)
        if refused:
            return REFUSED_EXIT, refused
    # The in-flight marker covers the wait too: a queued gate must not be compacted away.
    with inflight_marker(repo, label):
        # A gate inside a gate is part of its parent's run: it neither queues nor moves.
        if not port_guard.nested():
            if cheap and label == gate_route.GATE_LABEL:
                gate_stage.phase("cheap", _marker_path())
                stopped = _run_cheap(repo, label, argv)
                if stopped is not None:
                    return stopped
            gate_stage.phase("queued", _marker_path())
            settings = gate_settings.read()
            for note in settings.notes:
                _note(f"⚠️ GATE_SETTINGS {note}")
            return _run_routed(repo, label, argv, units, timeout_s, settings)
        gate_stage.phase("queued", _marker_path())
        with port_guard.slot(repo.name, say=_note) as slot_env:
            return _run_in_slot(repo, label, argv, units, timeout_s, slot_env)


def _refusal(repo: Path, label: str, argv: List[str], flake_check: bool) -> str:
    """The ``EVIDENCE=refused`` line for a gate that must not run, after saying why on stderr; empty when it may."""
    if os.environ.get(unit_ledger.ONLY_ENV, "").strip():
        _note(f"❌ gate refused: {unit_ledger.ONLY_ENV} narrows this run, so its result cannot stand for the gate. "
              "Run the named units directly, without gate_evidence.py.")
        return f"EVIDENCE=refused label={label} reason=narrowed"
    if flake_check:
        return ""
    evidence_path = git_path(repo, EVIDENCE_NAME)
    record = _load(evidence_path).get(label) if evidence_path else None
    if not isinstance(record, dict) or not _judged(record) or record.get("cmd_sha256") != _sha(_cmd_text(argv)):
        return ""
    current, _ = tree_hash(repo)
    if current is None or record.get("wtree") != current:
        return ""
    passed = record["exit"] == 0
    if passed and mac_nightly_state(repo, label)[0] == "unknown":
        return ""  # the pass stands, but its output was not read to the end: only another run can answer that
    verdict = "passed" if passed else "failed"
    why = f" ({record['early_stop']})" if record.get("early_stop") else ""
    step = ("Use that result: `check` prints FRESH." if passed else
            "Fix the failure, run only the failed and affected tests directly (no gate queue), then run the gate once.")
    _note(f"❌ gate refused: this exact tree already {verdict} the gate at {record.get('utc')}{why}. {step} "
          "To repeat it on the same tree because the result may be a flake, add --flake-check.")
    return f"EVIDENCE=refused label={label} reason=already_judged verdict={verdict} wtree={current[:12]}"


def _judged(record: Dict[str, object]) -> bool:
    """Did this record's run reach a verdict on its tree? The cheap checks alone, or a run cut short, did not."""
    code = record.get("exit")
    if record.get("cheap_only") or not isinstance(code, int) or isinstance(code, bool):
        return False
    return 0 <= code < SIGNAL_EXIT and code not in NO_VERDICT_EXITS


def _run_cheap(repo: Path, label: str, argv: List[str]) -> Optional[Tuple[int, str]]:
    """``run``'s answer when a cheap check failed, or ``None`` when the gate may queue."""
    started = time.monotonic()
    failed = cheap_checks.run(repo, _note)
    if not failed:
        return None
    seconds = time.monotonic() - started
    before = tree_hash(repo)
    _log_gate_run(repo, CHEAP_LABEL, 1, gate_route.LOCAL, seconds, before[0])
    facts: Dict[str, object] = {"where": gate_route.LOCAL, "seconds": round(seconds), "cheap_only": True,
                                "early_stop": f"cheap checks before the queue: {', '.join(failed)}"}
    return 1, _record(repo, label, argv, 1, before, facts, [], False)


def _run_routed(repo: Path, label: str, argv: List[str], units: bool, timeout_s: Optional[float],
                settings: gate_settings.Settings) -> Tuple[int, str]:
    """Run the gate on a host or here, whichever is free first: one queued here goes to a host that frees."""
    queued = gate_route.Queued()
    since_ns, waited = time.time_ns(), 0.0
    result = _run_on_host(repo, label, argv, units, timeout_s, settings, queued)
    while result is None:
        started = time.monotonic()
        try:
            with port_guard.slot(repo.name, say=_note, limit=settings.max_local, waiting=queued.look,
                                 since_ns=since_ns, waited_s=waited) as slot_env:
                return _run_in_slot(repo, label, argv, units, timeout_s, slot_env, settings.max_local)
        except gate_route.HostFree as free:
            # Time on a host is not time in the queue, so only this wait counts towards its bound.
            waited += time.monotonic() - started
            _note(f"ℹ️ gate route: {free.host.alias} is idle after {waited:.0f}s in the queue here")
            result = _run_on_host(repo, label, argv, units, timeout_s,
                                  settings._replace(mode=gate_settings.ALWAYS, hosts=(free.host,)), queued)
            if queued.hosts:
                queued.hosts = settings.hosts
    return result


def _run_on_host(repo: Path, label: str, argv: List[str], units: bool, timeout_s: Optional[float],
                 settings: gate_settings.Settings, queued: gate_route.Queued) -> Optional[Tuple[int, str]]:
    """``run``'s answer from a gate host, or ``None`` when the gate runs here."""
    own_reason = ("the gate reports per-unit history" if units or _wants_units(argv)
                  else "the run has a time ceiling" if timeout_s is not None else "")
    before: Tuple[Optional[str], str] = (None, "")

    def tree_of() -> Tuple[Optional[str], str]:
        nonlocal before
        before = tree_hash(repo)
        return before

    started = time.monotonic()
    done = gate_route.send(repo, label, settings, own_reason=own_reason, tree_of=tree_of,
                           busy=lambda: port_guard.wait_reason(settings.max_local), say=_note, queued=queued)
    if done is None:
        return None
    seconds = time.monotonic() - started
    _log_gate_run(repo, label, done.code, done.where, seconds, before[0], done.ran_here)
    where = {"where": done.where, "seconds": round(seconds), "not_run": done.not_run, "skipped": done.skipped, "ran_here": done.ran_here}
    return done.code, _record(repo, label, argv, done.code, before, where, mac_nightly_paths(done.output), done.probe_read)


def _run_in_slot(repo: Path, label: str, argv: List[str], units: bool, timeout_s: Optional[float],
                 slot_env: Dict[str, str], gates: int = port_guard.MAX_GATES) -> Tuple[int, str]:
    before = tree_hash(repo)
    sys.stdout.flush()
    sys.stderr.flush()
    run_dir = Path(tempfile.mkdtemp(prefix="gate_units_")) if units or _wants_units(argv) else None
    started = time.monotonic()
    probes: List[str] = []
    scanned = False
    try:
        env = dict(os.environ)
        if run_dir:
            env = {**unit_ledger.unit_env(run_dir, before[0]),
                   unit_ledger.EARLY_STOP_ENV: str(run_dir / unit_ledger.EARLY_STOP_FILE)}
        if slot_env:  # a gate inside a gate runs under its parent's worker tokens
            env = {**env, **gate_workers.env_for(repo, gates, env, _note)}
        code, probes, scanned = _run_gate(argv, repo, _with_stage_file({**env, **slot_env}), timeout_s)
    except OSError as exc:
        print(f"gate_evidence: could not start {argv[0]!r}: {exc}", file=sys.stderr)
        code = 127
    seconds = time.monotonic() - started
    facts: Dict[str, object] = {"where": gate_route.LOCAL, "seconds": round(seconds)}
    stopped = _early_stop(run_dir) if run_dir else ""
    if stopped:
        facts["early_stop"] = stopped
        code = code or 1  # checks were left unrun, so an exit 0 would claim what nothing established
    partly = _partly_run(run_dir) if run_dir else []
    if partly:
        facts["partly_run"] = partly
    _log_gate_run(repo, label, code, gate_route.LOCAL, seconds, before[0])
    line = _record(repo, label, argv, code, before, facts, probes, scanned)
    if run_dir is not None:
        _record_units(run_dir, label, before[0], code, seconds)
    return code, line


def _with_stage_file(env: Dict[str, str]) -> Dict[str, str]:
    """``env`` naming this run's marker, or naming none: a parent gate's marker is never this run's to write."""
    env.pop(gate_stage.STAGE_ENV, None)
    marker = _marker_path()
    if marker.is_file():
        env[gate_stage.STAGE_ENV] = str(marker)
    return env


def _early_stop(run_dir: Path) -> str:
    """Why the gate stopped before its last unit; empty when it did not. An unreadable report still counts as one."""
    report = run_dir / unit_ledger.EARLY_STOP_FILE
    if not report.exists():
        return ""
    try:
        return report.read_text(encoding="utf-8").strip() or "no reason given"
    except (OSError, ValueError) as exc:
        return f"the reason could not be read ({type(exc).__name__})"


def _partly_run(run_dir: Path) -> List[str]:
    """The units this run's report names as partly run."""
    rows = unit_ledger.read_report(run_dir / unit_ledger.UNITS_FILE)
    return sorted(str(r.get("unit")) for r in rows if r.get("status") == unit_ledger.PARTLY)


def _record(repo: Path, label: str, argv: List[str], code: int, hashed: Tuple[Optional[str], str],
            facts: Dict[str, object], probes: List[str], scanned: bool) -> str:
    """Bind the run to the tree it ran on; the ``EVIDENCE=...`` line. ``hashed`` is ``tree_hash`` before the run."""
    before, reason = hashed
    after, after_reason = tree_hash(repo) if before else (None, reason)
    evidence_path = git_path(repo, EVIDENCE_NAME)
    if evidence_path is None:
        return "EVIDENCE=not_recorded reason=not a git working tree"
    data = _load(evidence_path)
    # Kept even when the pass itself is not recorded: a probe change the gate reported stays reported.
    data[label + MAC_SUFFIX] = {"paths": probes, "complete": scanned, "exit": code,
                                "wtree": after if before == after else None}
    if probes:
        print(f"gate_evidence: {mac_nightly_line(probes)}", file=sys.stderr)
    if before is None or after is None:
        why = reason or after_reason
    elif before != after:
        why = "tree changed during the run: " + ", ".join(changed_paths(repo, before, after))
    else:
        why = ""
    if why:
        data.pop(label, None)
        _store(evidence_path, data)
        return f"EVIDENCE=not_recorded label={label} reason={why}"
    cmd = _cmd_text(argv)
    data[label] = {"cmd": cmd, "cmd_sha256": _sha(cmd), "exit": code, "wtree": after,
                   "utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **facts}
    _store(evidence_path, data)
    early = " result=failed,early_stop" if facts.get("early_stop") else ""
    partly = f" partly_run={len(facts['partly_run'])}" if facts.get("partly_run") else ""
    return f"EVIDENCE=recorded label={label} exit={code} wtree={after[:12]} where={facts['where']}{partly}{early}"


def _log_gate_run(repo: Path, label: str, code: int, where: str, seconds: float, wtree: Optional[str],
                  ran_here: Sequence[str] = ()) -> None:
    """Count this run for the lane log and the host history; never changes the gate's result."""
    try:
        lane_store.record_gate(repo, label, code, where=where, seconds=seconds, wtree=wtree, ran_here=ran_here)
    except (OSError, ValueError, TimeoutError) as exc:
        print(f"gate_evidence: lane log not written: {type(exc).__name__}", file=sys.stderr)


def _record_units(run_dir: Path, label: str, wtree: Optional[str], code: int, seconds: float) -> None:
    """Fold the run's unit report into the ledger; a ledger problem is logged, never the gate's verdict."""
    try:
        written = unit_ledger.record_run(run_dir, label=label, wtree=wtree, exit_code=code, seconds=seconds)
        print(f"gate_evidence: ledger rows={written}", file=sys.stderr)
    except OSError as exc:
        print(f"gate_evidence: unit ledger not written: {type(exc).__name__}", file=sys.stderr)
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def check(repo: Path, label: str, expect_cmd: Optional[str] = None) -> Tuple[str, str]:
    """``(FRESH|STALE|MISSING|UNKNOWN, detail)`` for ``label`` against the current tree."""
    current, reason = tree_hash(repo)
    if current is None:
        return "UNKNOWN", reason
    evidence_path = git_path(repo, EVIDENCE_NAME)
    record = _load(evidence_path).get(label) if evidence_path else None
    if isinstance(record, dict) and record.get("early_stop"):
        return "MISSING", f"the last run of {label} failed, early stop: {record['early_stop']}"
    if not isinstance(record, dict) or record.get("exit") != 0:
        return "MISSING", "no recorded passing run for " + label
    if expect_cmd is not None and record.get("cmd_sha256") != _sha(expect_cmd.strip()):
        return "MISSING", f"recorded command differs: {record.get('cmd')!r}"
    if record.get("wtree") != current:
        paths = changed_paths(repo, str(record.get("wtree")), current)
        return "STALE", "changed since the recorded run: " + (", ".join(paths) or "unknown paths")
    partly = record.get("partly_run")
    partly_note = f"; partly run: {', '.join(partly)}" if partly else ""
    return "FRESH", f"recorded {record.get('utc')}: {record.get('cmd')}{partly_note}{host_note(record)}"


def host_note(record: Dict[str, object]) -> str:
    """The ``GATE_HOST=`` line a PR's Validation section carries and, for a gate host, what did not run there."""
    where = record.get("where", "unknown")
    again = ", ".join(str(stage) for stage in record.get("ran_here") or [])
    line = f"\nGATE_HOST={where} wall={record.get('seconds', 'unknown')}s" + (f" also run on the PC: {again}" if again else "")
    if where in (gate_route.LOCAL, "unknown"):
        return line
    rows = [str(row) for row in record.get("not_run") or []]
    lines = [line, f"where={where} not_run={len(rows)} tests_skipped_there={record.get('skipped')}"]
    # A left-out stage is a whole check, so every one is named; the tests are capped.
    stages = [row for row in rows if row.startswith("stage ")]
    tests = [row for row in rows if not row.startswith("stage ")]
    lines += [f"NOT_RUN={row}" for row in stages + tests[:NOT_RUN_SHOWN]]
    if len(tests) > NOT_RUN_SHOWN:
        lines.append(f"NOT_RUN=… {len(tests) - NOT_RUN_SHOWN} more in {EVIDENCE_NAME}")
    return "\n".join(lines)


def check_red(repo: Path, label: str = "red") -> Tuple[str, str]:
    """``(RED|NOT_RED|SAME_TREE|MISSING|UNKNOWN, detail)``: did ``label`` fail on a tree other than this one?

    A bug fix's regression test must be seen failing before the fix. ``run`` records a failing exit too, so the
    record is the proof, provided it was taken on a different tree (the pre-fix one) than the tree being shipped.
    Exit 127 means the command never started, which proves nothing about the code.
    """
    current, reason = tree_hash(repo)
    if current is None:
        return "UNKNOWN", reason
    evidence_path = git_path(repo, EVIDENCE_NAME)
    record = _load(evidence_path).get(label) if evidence_path else None
    if not isinstance(record, dict) or not isinstance(record.get("wtree"), str):
        return "MISSING", f"no recorded run for {label}"
    code = record.get("exit")
    if not isinstance(code, int) or isinstance(code, bool) or code in (0, 127):
        return "NOT_RED", f"the recorded run of {label} did not fail (exit {code!r})"
    if record.get("wtree") == current:
        return "SAME_TREE", f"the failing run of {label} was on this very tree; it must be a different tree (the pre-fix one)"
    return "RED", f"recorded {record.get('utc')}: exit {code} on {str(record['wtree'])[:12]}, fix tree {current[:12]}"


def _probe_ratchet_adopted(repo: Path) -> Optional[bool]:
    """Does this tree enable the probe fake ratchet, the only printer of the line? ``None`` when that can't be told."""
    try:
        res = run_git(["-C", str(repo), "rev-parse", "--show-toplevel"], timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0 or not res.stdout.strip():
        return None
    data, error = fleet_toml.load_checked(Path(res.stdout.strip()))
    if error:
        return None
    return (fleet_toml.table(data, "probe_fake_ratchet") or {}).get("enabled") is True


def mac_nightly_state(repo: Path, label: str = "gate") -> Tuple[str, List[str], str]:
    """``(unverified|none|unknown, probe paths, reason)`` from what the recorded run of ``label`` printed."""
    evidence_path = git_path(repo, EVIDENCE_NAME)
    seen = _load(evidence_path).get(label + MAC_SUFFIX) if evidence_path else None
    seen = seen if isinstance(seen, dict) else None
    if seen and seen.get("paths"):
        return "unverified", [str(p) for p in seen["paths"]], ""
    if _probe_ratchet_adopted(repo) is False:
        return "none", [], ""
    if seen is None:
        return "unknown", [], f"no run of {label} has had its output read; run it through `run --label {label}`"
    if not seen.get("complete") or seen.get("exit") != 0:
        return "unknown", [], f"the last run of {label} failed or its output was not read to the end"
    current, reason = tree_hash(repo)
    if current is None or seen.get("wtree") != current:
        return "unknown", [], reason or f"the output read is from another tree; re-run {label}"
    return "none", [], ""


def _print_history(since: str, root: Path) -> int:
    """Gate runs per host and the merges that relied on each; exit 2 when nothing is recorded or the date is bad."""
    start = lane_store.parse_ts(f"{since}T00:00:00Z")
    if start is None:
        print("GATE_HISTORY=unknown reason=--since is not a YYYY-MM-DD date")
        return 2
    rows = gate_history.gates(lane_store.read_rows(lane_store.events_file()), start)
    landed, unread = gate_history.merges(root, start) if rows else ([], [])
    lines = gate_history.report(rows, landed, unread)
    print("\n".join(lines))
    return 0 if rows else 2


_CHECK_EXIT = {"FRESH": 0, "STALE": 1, "MISSING": 1, "UNKNOWN": 2}
_CHECK_RED_EXIT = {"RED": 0, "NOT_RED": 1, "SAME_TREE": 1, "MISSING": 1, "UNKNOWN": 2}


def main(argv: Optional[List[str]] = None) -> int:
    ensure_utf8_stdio()
    raw = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in raw:
        split = raw.index("--")
        raw, command = raw[:split], raw[split + 1:]
    parser = argparse.ArgumentParser(description="Gate evidence bound to a tree hash (fleet-config#957).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    run_p = sub.add_parser("run")
    run_p.add_argument("--label", required=True)
    run_p.add_argument("--repo", type=Path, default=Path.cwd())
    run_p.add_argument("--units", action="store_true", help="record per-unit history for a gate that reports it")
    run_p.add_argument("--timeout-s", type=float, help=f"end the gate's process tree past this; exit {TIMED_OUT_EXIT}")
    run_p.add_argument("--no-cheap", action="store_true", help="queue without the cheap checks; the gate is unchanged")
    run_p.add_argument("--flake-check", action="store_true",
                       help="repeat the gate on a tree it already judged, to tell a flake from a real result")
    chk = sub.add_parser("check")
    chk.add_argument("--label", required=True)
    chk.add_argument("--repo", type=Path, default=Path.cwd())
    chk.add_argument("--expect-cmd")
    red = sub.add_parser("check-red")
    red.add_argument("--label", default="red")
    red.add_argument("--repo", type=Path, default=Path.cwd())
    mac = sub.add_parser("mac-nightly")
    mac.add_argument("--label", default="gate")
    mac.add_argument("--repo", type=Path, default=Path.cwd())
    past = sub.add_parser("history")
    past.add_argument("--since", required=True, help="a UTC date, YYYY-MM-DD")
    past.add_argument("--root", type=Path, default=fleet_dirs.fleet_root(), help="the folder of the fleet's repos")
    args = parser.parse_args(raw)
    if args.cmd == "history":
        return _print_history(args.since, args.root)
    repo = args.repo.resolve()

    if args.cmd == "run":
        if not command:
            parser.error("run needs a command after --")
        code, line = run(repo, args.label, command, units=args.units, timeout_s=args.timeout_s, cheap=not args.no_cheap,
                         flake_check=args.flake_check)
        sys.stdout.flush()
        print(line, flush=True)
        return code
    if args.cmd == "mac-nightly":
        state, paths, detail = mac_nightly_state(repo, args.label)
        print(f"MAC_NIGHTLY={state}")
        if paths:
            print(mac_nightly_line(paths))
        if detail:
            print(detail, file=sys.stderr)
        return 2 if state == "unknown" else 0
    if args.cmd == "check-red":
        state, detail = check_red(repo, args.label)
        print(state)
        print(detail, file=sys.stderr)
        return _CHECK_RED_EXIT[state]
    state, detail = check(repo, args.label, args.expect_cmd)
    print(state)
    print(detail, file=sys.stderr)
    return _CHECK_EXIT[state]


if __name__ == "__main__":
    sys.exit(main())
