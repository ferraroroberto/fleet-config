"""Tests for skills/_lib/gate_remote/ and its wiring in gate_evidence.py (fleet-config#2794).

The runner is faked at its spawn, so nothing leaves this PC; the tree hash, the evidence file and the slot
folder are real, in temp repos. Slot holders are markers of this process, which is alive.

Run: `.venv/Scripts/python.exe tests/unit/gate_remote/test_gate_remote.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import box_lock  # noqa: E402
import gate_evidence as ge  # noqa: E402
from gate_remote import history, route, settings  # noqa: E402
from git_run import run_git  # noqa: E402
from lane_log import store as lane_store  # noqa: E402
from port_sampler import guard  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

OK_CMD = [sys.executable, "-c", "pass"]
PRIVATE = "scripts/ratchets/personal_data_ratchet.py: its terms never leave the PC"
SHOTS = "scripts/shots.py: this PC's rendering"
ADOPTED = f'[ci.remote_gate]\npython = "3.14"\ncommands = [["python", "-V"]]\nnot_run = {json.dumps([PRIVATE, SHOTS])}\n'
HOSTS = (settings.Host("box.a", "user@one.example"), settings.Host("box-b", "user@two.example"))
SECRET = "one.example"


Queued = route.Queued


class Bench:
    """One adopted repo, a runner that answers from a script, and what was asked of it."""

    def __init__(self, root: Path) -> None:
        self.root, self.repo = root, init_repo(empty_commit=False)
        self.slots = root / "state" / guard.SLOT_DIRNAME
        (root / "scaffold" / route.RUNNER_REL).parent.mkdir(parents=True)
        (root / "scaffold" / route.RUNNER_REL).write_text("", encoding="utf-8")
        self.asked, self.stages = [], []
        self.stage_code = 0
        # A queued gate's question to each host, and what the slots become once a host is asked for real.
        self.idle, self.probed, self.busy_after_ask = lambda alias: False, [], None
        self.toml(ADOPTED)

    def toml(self, text: str) -> None:
        (self.repo / ".fleet.toml").write_text(text, encoding="utf-8")

    def busy(self, count: int) -> None:
        shutil.rmtree(self.slots, ignore_errors=True)
        for _ in range(count):
            box_lock.write_marker(box_lock.SHARED, "other-lane", self.slots)

    def gate(self, mode: str, answers=(), label: str = "gate", limit: int = 2, wait_minutes: float = 0, **kwargs):
        """Run the gate; (exit code, evidence line, stderr, where the record says it ran)."""
        self.asked.clear()
        self.stages.clear()
        self.probed.clear()
        script = list(answers)

        def run(argv, env, say):
            alias = argv[argv.index("--host") + 1]
            self.asked.append((alias, env[route.HOSTS_ENV], argv))
            word, reason, skips = script.pop(0)
            if self.busy_after_ask is not None and not script:
                self.busy(self.busy_after_ask)
            tree = "0" * 40 if reason == "other-tree" else ge.tree_hash(self.repo)[0]
            lines = [f"REMOTE_GATE_SKIP={s}" for s in skips]
            lines.append(f"REMOTE_GATE={word} reason={reason} host={alias} tree={tree} skipped={len(skips)} seconds=2")
            return route.EXITS[word], "\n".join(lines) + "\n"

        def stage_run(_repo, stage):
            self.stages.append(stage.argv[-1])
            return self.stage_code, "MAC_NIGHTLY: unverified (this diff changes probe module(s) src/p.py; x)\n"

        def host_idle(host):
            self.probed.append(host.alias)
            return self.idle(host.alias)

        send, err = route.send, io.StringIO()
        queued = lambda: Queued(idle=host_idle)  # noqa: E731 -- the class is patched below, so it is bound first
        with mock.patch.object(ge.gate_settings, "read", lambda: settings.Settings(mode, HOSTS, limit, ())), \
                mock.patch.object(ge.gate_route, "send", lambda *a, **k: send(
                    *a, **k, scaffold=self.root / "scaffold", run=run, stage_run=stage_run)), \
                mock.patch.object(guard, "port_use", lambda: guard.Reading(1.0, "free")), \
                mock.patch.object(ge.gate_route, "Queued", queued), mock.patch.object(route, "RETRY_EVERY_S", 0), \
                mock.patch.object(guard, "MAX_WAIT_MINUTES", wait_minutes), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            # The cheap checks run before any routing and have their own suite, tests/unit/gate_cheap.
            # One unchanged tree is gated over and over here, which only a marked rerun may do.
            code, line = ge.run(self.repo, label, OK_CMD, cheap=False, flake_check=True, **kwargs)
        record = ge._load(ge.git_path(self.repo, ge.EVIDENCE_NAME)).get(label) or {}
        return code, line, err.getvalue(), record.get("where")


PASS = ("pass", "ok", (f"stage {PRIVATE} ", f"stage {SHOTS} ", "skipped tests/test_a.py::test_win needs Windows"))
BUSY = ("unknown", "busy", ())


def stays_here(b: Bench) -> None:
    b.busy(2)
    code, line, err, where = b.gate("off")
    check(code == 0 and not b.asked and where == "local", f"off: a full PC still gates here -- {line}")
    check("PORT_GUARD=timeout" in err and "GATE_ROUTE=local reason=mode off" in err,
          f"off: it queues for a local slot as before, and says why -- {err}")
    check(ge.check(b.repo, "gate", ge._cmd_text(OK_CMD))[0] == "FRESH", "off: the local record is FRESH")
    b.busy(1)
    _, _, err, where = b.gate("when-busy")
    check(not b.asked and where == "local" and "a local slot is free" in err, f"when busy: a free slot is used -- {err}")
    b.busy(2)
    for argv, missing in ((["python", "-m", "fleet_ratchets.docs_ratchet"], []), (["python", "scripts/gates/docs_ratchet_gate.py"], []),
                          (["python", "-m", "fleet_ratchets.run_ratchets"], []), (["python", "x_docs_ratchet.py"], ["docs_ratchet"])):
        b.toml("[docs_ratchet]\nenabled = true\n")
        check(route.uncovered(b.repo, {"commands": [argv]}) == missing, f"{argv[-1]} leaves out {missing}")
    b.toml(ADOPTED)
    for name, kwargs in (("another label", {"label": "e2e-full"}), ("per-unit history", {"units": True}),
                         ("a time ceiling", {"timeout_s": 60})):
        _, _, err, where = b.gate("always", **kwargs)
        check(not b.asked and where == "local", f"{name} is never sent -- {err}")
    b.toml(ADOPTED + "[docs_ratchet]\nenabled = true\n[off_ratchet]\nenabled = false\n[personal_data_ratchet]\nenabled = true\n")
    _, _, err, where = b.gate("always")
    check(not b.asked and where == "local" and "does not cover docs_ratchet\n" in err,
          f"an enabled ratchet the table does not name keeps the gate here, by name -- {err}")
    b.toml('[ci.remote_gate]\nskip_reason = "needs the PC"\n')
    _, _, err, where = b.gate("always")
    check(not b.asked and where == "local" and "keeps its gate here: needs the PC" in err,
          f"a repo that opts out is never sent, and its reason is printed -- {err}")
    b.toml('layer = "x"\n')
    _, _, err, where = b.gate("always")
    check(not b.asked and where == "local" and "not adopted" in err, f"a repo without the table is never sent -- {err}")
    b.toml(ADOPTED)


def goes_to_a_host(b: Bench) -> None:
    b.busy(2)
    code, line, err, where = b.gate("when-busy", [PASS])
    check(code == 0 and where == "box.a" and "where=box.a" in line, f"when busy: the third gate runs on the host -- {line} {err}")
    check("PORT_GUARD" not in err, f"a gate on a host takes no local slot -- {err}")
    alias, hosts_env, argv = b.asked[0]
    check(alias == "box-a" and hosts_env == "box-a=user@one.example" and SECRET not in " ".join(argv) + err + line,
          "the destination reaches the runner by environment only, and is never printed")
    state, detail = ge.check(b.repo, "gate", ge._cmd_text(OK_CMD))
    check(state == "FRESH" and "where=box.a" in detail, f"the host's evidence is accepted for the same tree -- {detail}")
    check(f"NOT_RUN=stage {SHOTS}" in detail and "test_win" in detail, f"what did not run there is named -- {detail}")
    (b.repo / "new.txt").write_text("x", encoding="utf-8")
    check(ge.check(b.repo, "gate")[0] == "STALE", "and rejected for another tree")
    (b.repo / "new.txt").unlink()
    b.busy(0)
    check(b.gate("always", [PASS])[3] == "box.a", "always: a host is preferred while slots are free")
    code, _, _, where = b.gate("always", [("fail", "gate-failed", ())])
    check(code == 1 and where == "box.a" and ge.check(b.repo, "gate")[0] == "MISSING", "a host's fail is a red gate")
    check(b.gate("always", [BUSY, PASS])[3] == "box-b", "a busy host: the next one is asked")


def unknown_runs_here(b: Bench) -> None:
    b.busy(0)
    for answers, asked in (([BUSY, ("unknown", "unreachable", ())], 2), ([("unknown", "timeout", ())], 1),
                           ([("pass", "other-tree", ())], 1)):
        code, _, err, where = b.gate("always", answers)
        check(code == 0 and where == "local" and len(b.asked) == asked and "PORT_GUARD=ok" in err,
              f"{answers[-1][1]}: the gate runs here at once, never on a host's unknown -- {err}")
    tree = "a" * 40
    line = f"REMOTE_GATE=pass reason=ok host=box tree={tree} skipped=0 seconds=1"
    check(route.parse(0, line, tree).word == "pass", "a pass line with exit 0 is a pass")
    for name, code, text in (("unfinished", None, line), ("silent", 0, ""), ("contradicted", 1, line),
                             ("doubled", 0, f"{line}\n{line}")):
        check(route.parse(code, text, tree).word == "unknown", f"a {name} runner is unknown, never a pass")


def queued_gate_moves(b: Bench) -> None:
    """A gate waiting for a local slot goes to a host that frees, and comes back if that host does not settle it."""
    b.busy(2)
    b.idle = lambda alias: alias == "box-b"
    code, _, err, where = b.gate("when-busy", [BUSY, BUSY, PASS], wait_minutes=5)
    check(code == 0 and where == "box-b" and b.probed == ["box.a", "box-b"] and "PORT_GUARD" not in err,
          f"both hosts were busy, one frees: the queued gate runs there -- {b.probed} {err}")
    check([p.name for p in b.slots.iterdir() if p.name.startswith(box_lock.QUEUE)] == [], "its queue ticket is gone")
    code, _, err, where = b.gate("when-busy", [BUSY, BUSY, BUSY, PASS], wait_minutes=5)
    check(where == "box-b" and err.count("is idle after") == 2, f"beaten to the host, it queues and asks again -- {err}")
    b.busy_after_ask = 0
    code, _, err, where = b.gate("when-busy", [BUSY, BUSY, ("unknown", "timeout", ())], wait_minutes=5)
    check(code == 0 and where == "local" and err.count("is idle after") == 1 and "PORT_GUARD=ok" in err,
          f"a host spent on it without a verdict: the gate runs here and asks no more -- {err}")
    b.busy_after_ask = None
    b.busy(2)
    b.toml('layer = "x"\n')
    _, _, _, where = b.gate("when-busy")
    check(where == "local" and not b.probed, "a repo that is not adopted never asks a host while it waits")
    b.toml(ADOPTED)

    # ---- how often it asks, and what counts as idle ----
    now, asked = [0.0], []
    queued = Queued(idle=lambda host: bool(asked.append(host.alias)), clock=lambda: now[0])
    queued.hosts = HOSTS[:1]
    for now[0] in (1.0, route.RETRY_EVERY_S, route.RETRY_EVERY_S + 1.0, route.RETRY_EVERY_S * 2.0):
        queued.look()
    check(len(asked) == 2, f"a host is asked once per interval, not on every look -- {asked}")
    for name, code, out, idle in (("idle", 0, "idle\n", True), ("held", 0, "held\n", False), ("silent", 0, "", False),
                                  ("unreachable", 255, "", False), ("failed", 1, "idle\n", False)):
        done = subprocess.CompletedProcess([], code, out, "")
        with mock.patch.object(route.shutil, "which", return_value="ssh"), \
                mock.patch.object(route.subprocess, "run", return_value=done):
            check(route.host_idle(HOSTS[0]) is idle, f"a host whose answer is {name}: idle is {idle}")
    with mock.patch.object(route.shutil, "which", return_value="ssh"), \
            mock.patch.object(route.subprocess, "run", side_effect=subprocess.TimeoutExpired("ssh", 1)):
        check(route.host_idle(HOSTS[0]) is False, "a host that does not answer in time is not idle")


def stages_kept_here(b: Bench) -> None:
    """A ratchet the host must not run is run here, so a host's pass never hides it."""
    script = b.repo / PRIVATE.partition(":")[0]
    script.parent.mkdir(parents=True)
    script.write_text("", encoding="utf-8")
    (b.repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    (b.repo / ".venv" / "bin").mkdir(parents=True)
    (b.repo / ".venv" / "bin" / "python").write_text("", encoding="utf-8")
    b.toml(ADOPTED + "[probe_fake_ratchet]\nenabled = true\n")
    b.busy(0)
    python = b.repo / ".venv" / "bin" / "python"
    python.rename(python.with_name("absent"))
    stages = route.local_stages(b.repo, route.table_of(b.repo)[0])
    check(stages[0].argv == [sys.executable, PRIVATE.partition(":")[0]], f"with no venv the PC's own ratchet still runs -- {stages}")
    python.with_name("absent").rename(python)
    b.gate("always", [PASS])
    check(sorted(b.stages) == ["fleet_ratchets.probe_fake_ratchet", PRIVATE.partition(":")[0]],
          f"the left-out ratchet and the probe ratchet run here, other stages do not -- {b.stages}")
    detail = ge.check(b.repo, "gate")[1]
    check("NOT_RUN=stage scripts/ratchets/personal_data" not in detail and SHOTS in detail, f"a stage run here is not listed as missing -- {detail}")
    check(ge.mac_nightly_state(b.repo)[:2] == ("unverified", ["src/p.py"]), "the Mac nightly line is read from it")
    b.stage_code = 1
    _, _, err, where = b.gate("always", [PASS])
    check(where == "local" and "did not pass on this PC" in err, f"one that fails here sends the gate here -- {err}")
    b.stage_code = 0


def host_history(b: Bench) -> None:
    """Every run leaves its host, and a report counts runs and merges per host without guessing."""
    since = lane_store.parse_ts("2000-01-01T00:00:00Z")
    b.busy(0)
    b.stage_code = 0
    lane_store.events_file().unlink()
    b.gate("off")
    b.gate("always", [PASS])
    here, there = history.gates(lane_store.read_rows(lane_store.events_file()), since)
    tree = ge.tree_hash(b.repo)[0]
    check((here["where"], there["where"]) == ("local", "box.a") and here["wtree"] == there["wtree"] == tree
          and isinstance(there["seconds"], int), f"a local and a routed run each leave host, tree and time -- {here} {there}")
    detail = ge.check(b.repo, "gate")[1]
    check("GATE_HOST=box.a wall=" in detail and "also run on the PC:" in detail, f"check gives the PR's line -- {detail}")
    check("GATE_HOST=unknown wall=unknowns" in ge.host_note({}), "a record from before the log is unknown, never local")
    with mock.patch.object(ge.lane_store, "record_gate", side_effect=OSError("full")):
        code, _, err, _ = b.gate("off")
    check(code == 0 and "lane log not written" in err, f"a failed write is said and never fails the gate -- {err}")
    old = {"ts": "2026-01-01T00:00:00Z", "kind": "gate", "label": "gate", "exit": 0}
    red = {**there, "where": "box-b", "exit": 1, "wtree": "red"}
    lines = history.report([here, there, old, red], [history.Merge("r", tree), history.Merge("r", "red")], ["gone"])
    check(lines[0] == "GATE_HISTORY=ok runs=4 box-b=1 (25%) box.a=1 (25%) local=1 (25%) unknown=1 (25%)", f"runs per host -- {lines}")
    check(lines[-2:] == ["MERGES=2 box.a=1 (50%) unmatched=1 (50%)", "NOT_READ=gone"],
          f"a merge counts for the host that passed its tree, a red proves none -- {lines}")
    check(history.report([])[0].startswith("GATE_HISTORY=unknown"), "no rows is unknown, not zero use")
    fleet = b.root / "fleet"
    for name in ("demo", "empty"):
        (fleet / name).mkdir(parents=True)
        run_git(["-C", str(fleet / name), "init", "-q", "-b", "main"])
        run_git(["-C", str(fleet / name), "remote", "add", "origin", f"https://github.com/ferraroroberto/{name}.git"])
    tree = run_git(["-C", str(fleet / "demo"), "write-tree"]).stdout.strip()
    commit = run_git(["-C", str(fleet / "demo"), "-c", "user.name=t", "-c", "user.email=t@example.com",
                      "commit-tree", tree, "-m", "x"]).stdout.strip()
    run_git(["-C", str(fleet / "demo"), "update-ref", "refs/remotes/origin/main", commit])
    projects = b.root / "projects.toml"
    projects.write_text("[demo]\n[empty]\n[global]\narchitecture_ignore = []\n", encoding="utf-8")
    got = history.merges(fleet, since, projects)
    check(got == ([history.Merge("demo", tree)], ["empty"]), f"merges are read by tree, an unreadable repo is named -- {got}")


def settings_checks(b: Bench) -> None:
    block = {"gate_remote_mode": "always", "gate_max_local": 3, "gate_hosts": [{"alias": "a", "destination": "u@h"}, "x"],
             "gate_env_hosts": [{"alias": "mac", "source": settings.HOST_ENV}, {"alias": "z", "source": "OTHER"}]}
    got = settings.resolve(block, lambda: "u@mac")
    check((got.mode, got.max_local, [h.alias for h in got.hosts], got.notes) == ("always", 3, ["a", "mac"], ()),
          f"the served settings are used as they are -- {got}")
    check(settings.resolve(block, lambda: None).hosts == (settings.Host("a", "u@h"),), "an unset Mac host is left out")
    for bad in (0, 11, True, "3", None):
        got = settings.resolve({**block, "gate_max_local": bad}, lambda: None)
        check(got.max_local == guard.MAX_GATES and "default:" in got.notes[0], f"limit {bad!r} is the default, and says so")
    check(settings.resolve({"gate_max_local": 2}).mode == "off", "a missing mode is off")
    with mock.patch.object(settings.launcher_scheme, "request", side_effect=OSError("down")):
        got = settings.read()
    check(got.mode == "off" and got.max_local == 2 and "default: launcher unreachable" in got.notes[0],
          f"an unreachable launcher keeps today's behaviour and says so -- {got}")

    # ---- the limit reaches the queue ----
    b.busy(2)
    check("PORT_GUARD=ok" in b.gate("off", limit=3)[2], "with the limit at 3 a third gate starts at once")
    b.busy(1)
    check("PORT_GUARD=timeout" in b.gate("off", limit=1)[2], "with the limit at 1 a second gate waits")


tmp = Path(tempfile.mkdtemp(prefix="gate_remote_"))
bench = Bench(tmp)
try:
    run_git(["-C", str(bench.repo), "add", "-A"])
    run_git(["-C", str(bench.repo), "commit", "-q", "-m", "init"])
    with mock.patch.dict(os.environ, {"CLAUDE_HOOKS_STATE_DIR": str(tmp / "state")}):
        os.environ.pop(guard.SLOT_ENV, None)  # this suite itself runs inside a gate
        stays_here(bench)
        goes_to_a_host(bench)
        unknown_runs_here(bench)
        queued_gate_moves(bench)
        stages_kept_here(bench)
        host_history(bench)
        settings_checks(bench)
finally:
    remove_dir(bench.repo)
    remove_dir(tmp)

_h.report_and_exit("test_gate_remote")
