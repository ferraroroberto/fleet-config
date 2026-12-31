"""Tests for what gate_evidence.py does before the queue: the cheap checks in skills/_lib/gate_cheap/
(fleet-config#2852) and the refusal to gate one unchanged tree twice (fleet-config#2853).

The repo, its ratchet scripts, the evidence file and the slot folder are real, in temp folders; only the
launcher's settings and the port reading are faked, so nothing depends on this machine's load.

Run: `.venv/Scripts/python.exe tests/unit/gate_cheap/test_gate_cheap.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import box_lock  # noqa: E402
import gate_evidence as ge  # noqa: E402
from gate_remote import settings  # noqa: E402
from git_run import run_git  # noqa: E402
from lane_log import store as lane_store  # noqa: E402
from port_sampler import guard  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

RAN = "gate-ran"  # ignored by git, so a gate that leaves it does not change the tree it is recorded for


class Bench:
    """One repo with a docs and a static ratchet, and what its gate and queue did."""

    def __init__(self, root: Path) -> None:
        self.repo, self.slots = init_repo(empty_commit=False), root / "state" / guard.SLOT_DIRNAME
        (self.repo / "scripts").mkdir()
        self.write(".gitignore", f"{RAN}\n")
        self.write(".fleet.toml", "[docs_ratchet]\nenabled = true\n[static_ratchet]\nenabled = true\n"
                                  "[comment_ratchet]\nenabled = false\n[security_ratchet]\nenabled = true\n")
        self.write("app.py", "import sys\n")
        self.ratchet("docs", "")
        self.ratchet("static", "")
        for args in (("add", "-A"), ("commit", "-q", "-m", "init")):
            assert run_git(["-C", str(self.repo), *args]).returncode == 0
        self.took_slot = False

    def write(self, name: str, text: str) -> None:
        (self.repo / name).write_text(text, encoding="utf-8")

    def ratchet(self, name: str, body: str) -> None:
        self.write(f"scripts/{name}_ratchet.py", body)

    def gate(self, label: str = "gate", **kwargs):
        """``(exit, evidence line, stderr, did the gate command start)``."""
        (self.repo / RAN).unlink(missing_ok=True)
        err, slot = io.StringIO(), guard.slot
        self.took_slot = False

        def watched(*args, **kw):
            self.took_slot = True
            return slot(*args, **kw)

        argv = [sys.executable, "-c", f"open({RAN!r}, 'w').close()"]
        with mock.patch.object(ge.gate_settings, "read", lambda: settings.Settings(settings.OFF, (), 2, ())), \
                mock.patch.object(guard, "port_use", lambda: guard.Reading(1.0, "free")), \
                mock.patch.object(guard, "slot", watched), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code, line = ge.run(self.repo, label, argv, **kwargs)
        return code, line, err.getvalue(), (self.repo / RAN).exists()


def clean_repo_queues(b: Bench) -> None:
    code, _, err, ran = b.gate()
    check(code == 0 and ran and b.took_slot, f"a clean repo queues and its gate runs ({err})")
    check("GATE_CHEAP=pass" in err and "checks=2" in err, f"only the enabled fast ratchets ran, not security ({err})")
    check(ge.check(b.repo, "gate")[0] == "FRESH", "the full gate's pass is the recorded one")


def failure_takes_no_slot(b: Bench) -> None:
    b.ratchet("docs", "print('README.md:3 too long')\nraise SystemExit(1)\n")
    code, line, err, ran = b.gate()
    check(code == 1 and not ran and not b.took_slot, "a failing cheap check ends the run with no slot and no gate")
    check("README.md:3 too long" in err and "failed=docs" in err, f"the finding is reported ({err})")
    check("result=failed,early_stop" in line, f"the evidence line says it is a failure ({line})")
    state, detail = ge.check(b.repo, "gate")
    check(state == "MISSING" and "cheap checks before the queue: docs" in detail, f"never read as a pass ({state} {detail})")
    labels = [row.get("label") for row in lane_store.read_rows(lane_store.events_file())]
    check(labels == ["gate", ge.CHEAP_LABEL], f"logged apart from the full gate's runs ({labels})")

    code, _, _, ran = b.gate(cheap=False)
    check(code == 0 and ran, "--no-cheap leaves the verdict to the full gate")
    code, _, err, ran = b.gate(label="e2e-full")
    check(code == 0 and ran and "GATE_CHEAP" not in err, "a run that is not the repo's gate has no cheap checks")
    marker = box_lock.write_marker(box_lock.SHARED, "outer", b.slots)
    with mock.patch.dict(os.environ, {guard.SLOT_ENV: str(marker)}):
        code, _, err, ran = b.gate()
    box_lock.release(marker)
    check(code == 0 and ran and "GATE_CHEAP" not in err, "a gate inside a gate does not repeat them")
    b.ratchet("docs", "")


def unanswered_goes_on(b: Bench) -> None:
    b.ratchet("docs", "raise SystemExit(3)\n")
    code, _, err, ran = b.gate()
    check(code == 0 and ran and "GATE_CHEAP=unknown" in err and "not_confirmed=docs" in err,
          f"not confirmed is left to the full gate and is not called a pass ({err})")
    script = b.repo / "scripts/docs_ratchet.py"
    script.unlink()
    _, _, err, ran = b.gate()
    check(ran and "not_confirmed=docs" in err, f"a ratchet that is not installed never reads as a finding ({err})")
    b.ratchet("docs", "")


def broken_file_is_caught(b: Bench) -> None:
    b.write("new_module.py", "def broken(:\n")
    _, _, err, ran = b.gate()
    check(not ran and "failed=byte-compile" in err and "new_module.py:1" in err, f"an untracked broken file stops here ({err})")
    (b.repo / "new_module.py").unlink()
    b.write("app.py", "import (\n")
    _, _, err, ran = b.gate()
    check(not ran and "app.py:" in err, f"so does a tracked one edited since the default branch ({err})")
    b.write("app.py", "import sys\n")
    (b.repo / "tests/fixtures").mkdir(parents=True)
    b.write("tests/fixtures/broken.py", "def broken(:\n")
    check(b.gate()[3], "a broken file kept as a fixture does not stop the gate")


def static_edit_is_gated(b: Bench) -> None:
    b.ratchet("static", "from pathlib import Path\nPath('app.py').write_text('import os\\n', encoding='utf-8')\n")
    code, line, err, ran = b.gate()
    check(code == 0 and ran and "commit them: app.py" in err, f"a file the static ratchet fixed is named ({err})")
    check(line.startswith("EVIDENCE=recorded") and ge.check(b.repo, "gate")[0] == "FRESH",
          f"the gate's evidence is for the fixed tree ({line})")


def judged_tree_is_refused(b: Bench) -> None:
    b.write("app.py", "import json\n")
    check(b.gate()[0] == 0, "fixture: the gate passes on a new tree")
    code, line, err, ran = b.gate()
    check(code == ge.REFUSED_EXIT and not ran and not b.took_slot, f"a second gate on that tree runs nothing ({code})")
    check("EVIDENCE=refused" in line and "verdict=passed" in line and "--flake-check" in err, f"it says why and what to do ({line} {err})")
    check(ge.check(b.repo, "gate")[0] == "FRESH", "the refusal keeps the recorded pass")
    check(b.gate(label="e2e-full")[3] and b.gate(label="e2e-full")[3], "only the repo's gate is held to one run")
    with mock.patch.dict(os.environ, {ge.unit_ledger.ONLY_ENV: "one_unit"}):
        code, line, _, ran = b.gate(flake_check=True)
    check(code == ge.REFUSED_EXIT and not ran and "reason=narrowed" in line, f"a run narrowed to some units is never the gate ({line})")

    evidence = ge.git_path(b.repo, ge.EVIDENCE_NAME)
    passed = ge._load(evidence)
    for fields, refused, what in (
            ({"exit": 1}, True, "a red one"),
            ({"exit": 1, "early_stop": "2 fast units failed"}, True, "an early stop"),
            ({"exit": 1, "early_stop": "docs", "cheap_only": True}, False, "the cheap checks alone"),
            ({"exit": 3}, False, "a busy box lock"),
            ({"exit": ge.TIMED_OUT_EXIT}, False, "a timeout"),
            ({"exit": 127}, False, "a command that never started"),
            ({"exit": 0xC000013A}, False, "a run that was killed"),
            ({"cmd_sha256": "other"}, False, "another command")):
        ge._store(evidence, {**passed, "gate": {**passed["gate"], **fields}})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            line = ge._refusal(b.repo, "gate", [sys.executable, "-c", f"open({RAN!r}, 'w').close()"], False)
        check(bool(line) is refused, f"{what} {'is' if refused else 'is not'} a verdict on the tree ({line!r})")
        if "early_stop" in fields and refused:
            check("2 fast units failed" in err.getvalue(), "the refusal repeats why the last gate failed")
    ge._store(evidence, passed)
    code, _, _, ran = b.gate(flake_check=True)
    check(code == 0 and ran, "a rerun marked as a flake check runs")
    b.write("app.py", "import re\n")
    check(b.gate()[3], "an edited tree gates without a mark")


tmp = Path(tempfile.mkdtemp(prefix="gate_cheap_"))
bench = Bench(tmp)
try:
    with mock.patch.dict(os.environ, {"CLAUDE_HOOKS_STATE_DIR": str(tmp / "state")}):
        os.environ.pop(guard.SLOT_ENV, None)  # this suite itself runs inside a gate
        clean_repo_queues(bench)
        failure_takes_no_slot(bench)
        unanswered_goes_on(bench)
        broken_file_is_caught(bench)
        static_edit_is_gated(bench)
        bench.ratchet("static", "")
        judged_tree_is_refused(bench)
finally:
    remove_dir(bench.repo)
    remove_dir(tmp)

_h.report_and_exit("test_gate_cheap")
