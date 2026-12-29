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
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import box_lock  # noqa: E402
import gate_evidence as ge  # noqa: E402
from gate_remote import route, settings  # noqa: E402
from git_run import run_git  # noqa: E402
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


class Bench:
    """One adopted repo, a runner that answers from a script, and what was asked of it."""

    def __init__(self, root: Path) -> None:
        self.root, self.repo = root, init_repo(empty_commit=False)
        self.slots = root / "state" / guard.SLOT_DIRNAME
        (root / "scaffold" / route.RUNNER_REL).parent.mkdir(parents=True)
        (root / "scaffold" / route.RUNNER_REL).write_text("", encoding="utf-8")
        self.asked, self.stages = [], []
        self.stage_code = 0
        self.toml(ADOPTED)

    def toml(self, text: str) -> None:
        (self.repo / ".fleet.toml").write_text(text, encoding="utf-8")

    def busy(self, count: int) -> None:
        shutil.rmtree(self.slots, ignore_errors=True)
        for _ in range(count):
            box_lock.write_marker(box_lock.SHARED, "other-lane", self.slots)

    def gate(self, mode: str, answers=(), label: str = "gate", limit: int = 2, **kwargs):
        """Run the gate; (exit code, evidence line, stderr, where the record says it ran)."""
        self.asked.clear()
        self.stages.clear()
        script = list(answers)

        def run(argv, env, say):
            alias = argv[argv.index("--host") + 1]
            self.asked.append((alias, env[route.HOSTS_ENV], argv))
            word, reason, skips = script.pop(0)
            tree = "0" * 40 if reason == "other-tree" else ge.tree_hash(self.repo)[0]
            lines = [f"REMOTE_GATE_SKIP={s}" for s in skips]
            lines.append(f"REMOTE_GATE={word} reason={reason} host={alias} tree={tree} skipped={len(skips)} seconds=2")
            return route.EXITS[word], "\n".join(lines) + "\n"

        def stage_run(_repo, stage):
            self.stages.append(stage.argv[-1])
            return self.stage_code, "MAC_NIGHTLY: unverified (this diff changes probe module(s) src/p.py; x)\n"

        send, err = route.send, io.StringIO()
        with mock.patch.object(ge.gate_settings, "read", lambda: settings.Settings(mode, HOSTS, limit, ())), \
                mock.patch.object(ge.gate_route, "send", lambda *a, **k: send(
                    *a, **k, scaffold=self.root / "scaffold", run=run, stage_run=stage_run)), \
                mock.patch.object(guard, "port_use", lambda: guard.Reading(1.0, "free")), \
                mock.patch.object(guard, "MAX_WAIT_MINUTES", 0), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code, line = ge.run(self.repo, label, OK_CMD, **kwargs)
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
    for name, kwargs in (("another label", {"label": "e2e-full"}), ("per-unit history", {"units": True}),
                         ("a time ceiling", {"timeout_s": 60})):
        _, _, err, where = b.gate("always", **kwargs)
        check(not b.asked and where == "local", f"{name} is never sent -- {err}")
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
    b.gate("always", [PASS])
    check(sorted(b.stages) == ["fleet_ratchets.probe_fake_ratchet", PRIVATE.partition(":")[0]],
          f"the left-out ratchet and the probe ratchet run here, other stages do not -- {b.stages}")
    detail = ge.check(b.repo, "gate")[1]
    check("personal_data" not in detail and SHOTS in detail, f"a stage run here is not listed as missing -- {detail}")
    check(ge.mac_nightly_state(b.repo)[:2] == ("unverified", ["src/p.py"]), "the Mac nightly line is read from it")
    b.stage_code = 1
    _, _, err, where = b.gate("always", [PASS])
    check(where == "local" and "did not pass on this PC" in err, f"one that fails here sends the gate here -- {err}")
    b.stage_code = 0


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
        stages_kept_here(bench)
        settings_checks(bench)
finally:
    remove_dir(bench.repo)
    remove_dir(tmp)

_h.report_and_exit("test_gate_remote")
