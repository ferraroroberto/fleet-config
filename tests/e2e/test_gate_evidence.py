"""Tests for skills/_lib/gate_evidence.py (fleet-config#957), against real temp repos.

Covers the acceptance cases: an edit or a new untracked file after a recorded
pass turns FRESH into STALE, committing identical content stays FRESH, a
mismatched --expect-cmd or a failing run is MISSING, a tree that changes
mid-run records nothing, the real index is byte-identical afterwards (in a
plain checkout and in a linked worktree, where `.git` is a file), and an
unreadable repo is UNKNOWN.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/e2e/test_gate_evidence.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import box_lock  # noqa: E402
import gate_evidence as ge  # noqa: E402
from git_run import run_git  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

PY = sys.executable
OK_CMD = [PY, "-c", "pass"]
MAC_LINE = ("MAC_NIGHTLY: unverified (this diff changes probe module(s) src/ports.py, src/proc/ps.py; "
            "per-platform fakes stand in until the next Mac nightly is green)")
MAC_PATHS = ["src/ports.py", "src/proc/ps.py"]
MAC_REPORT = "**Mac nightly:** unverified (src/ports.py, src/proc/ps.py)"


def git(repo: Path, *args: str) -> str:
    res = run_git(["-C", str(repo), *args])
    assert res.returncode == 0, f"git {args}: {res.stderr}"
    return res.stdout


def quiet_run(repo: Path, label: str, argv):
    with contextlib.redirect_stdout(io.StringIO()):
        return ge.run(repo, label, argv)


def index_bytes(repo: Path) -> bytes:
    return ge.git_path(repo, "index").read_bytes()


tmp = Path(tempfile.mkdtemp(prefix="gate_evidence_"))
# Gate runs are logged for the lane log; keep this suite's out of the real hooks-state folder.
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(tmp / "state")
# Hold a slot of its own, so a bare run of this suite never queues on the live box's port use.
os.environ[ge.port_guard.SLOT_ENV] = str(box_lock.write_marker(box_lock.SHARED, "suite", tmp / "slots"))
repo = init_repo(empty_commit=False)
try:
    (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")

    check(ge.check(repo, "gate")[0] == "MISSING", "no record yet -> MISSING")

    before_index = index_bytes(repo)
    code, line = quiet_run(repo, "gate", OK_CMD)
    check(code == 0 and line.startswith("EVIDENCE=recorded label=gate exit=0"),
          f"run: a passing command is recorded ({line})")
    check(ge.check(repo, "gate")[0] == "FRESH", "unchanged tree -> FRESH")
    check(index_bytes(repo) == before_index, "real index byte-identical after run + check")
    check(not any(p.name == ge.EVIDENCE_NAME for p in repo.iterdir()),
          "evidence lives outside the working tree")

    check(ge.check(repo, "gate", expect_cmd=ge._cmd_text(OK_CMD))[0] == "FRESH",
          "--expect-cmd matching the recorded command -> FRESH")
    check(ge.check(repo, "gate", expect_cmd="echo ok")[0] == "MISSING",
          "--expect-cmd differing from the recorded command -> MISSING, not FRESH")
    check(ge.check(repo, "e2e-full")[0] == "MISSING", "labels are independent")

    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    state, detail = ge.check(repo, "gate")
    check(state == "STALE" and "a.txt" in detail, f"editing a tracked file -> STALE naming it ({detail})")
    git(repo, "checkout", "-q", "--", "a.txt")
    check(ge.check(repo, "gate")[0] == "FRESH", "reverting the edit -> FRESH again")

    # fleet-config#1192: a same-size rewrite in the same second as the last index write. Git for Windows compares stat
    # times at one-second resolution, so such an edit is invisible to the stat cache unless git treats the entry as
    # "racily clean" (entry mtime >= the index file's mtime) and re-reads it. The hash works on a COPY of the index, so
    # the copy must keep the real index's mtime. Forced here rather than raced: file and index are both stamped to
    # the same instant, well in the past, so the outcome never depends on how fast the box ran this test.
    racy = init_repo(empty_commit=False)
    try:
        racy_file = racy / "a.txt"
        racy_file.write_text("one\n", encoding="utf-8")
        long_ago = time.time_ns() - 60 * 1_000_000_000
        os.utime(racy_file, ns=(long_ago, long_ago))
        git(racy, "add", "-A")
        git(racy, "commit", "-q", "-m", "init")
        os.utime(ge.git_path(racy, "index"), ns=(long_ago, long_ago))
        quiet_run(racy, "gate", OK_CMD)
        check(ge.check(racy, "gate")[0] == "FRESH", "same-second fixture: unchanged tree -> FRESH")
        racy_file.write_text("two\n", encoding="utf-8")  # same size as "one\n"
        os.utime(racy_file, ns=(long_ago, long_ago))        # and the very mtime the index entry recorded
        state, detail = ge.check(racy, "gate")
        check(state == "STALE" and "a.txt" in detail,
              f"a same-size edit in the same second as the index write -> STALE naming it, not a stat-cache FRESH ({state}: {detail})")
    finally:
        remove_dir(racy)

    (repo / "new.txt").write_text("fresh file\n", encoding="utf-8")
    check(ge.check(repo, "gate")[0] == "STALE", "adding an untracked non-ignored file -> STALE")
    (repo / "new.txt").unlink()
    (repo / ".env").write_text("SECRET=x\n", encoding="utf-8")
    check(ge.check(repo, "gate")[0] == "FRESH", "an ignored file (.env) does not change the hash")

    (repo / "b.txt").write_text("committed\n", encoding="utf-8")
    quiet_run(repo, "gate", OK_CMD)
    git(repo, "add", "b.txt")
    git(repo, "commit", "-q", "-m", "same content")
    check(ge.check(repo, "gate")[0] == "FRESH", "committing identical content keeps FRESH")

    code, line = quiet_run(repo, "gate", [PY, "-c", "import sys; sys.exit(3)"])
    check(code == 3, "run: exits with the command's own exit code")
    check(ge.check(repo, "gate")[0] == "MISSING", "a failing run leaves no passing record -> MISSING")
    from lane_log import store as lane_store
    runs = [e for e in lane_store.read_rows(lane_store.events_file()) if e.get("kind") == "gate"]
    check(runs and runs[-1]["exit"] == 3 and runs[-1]["label"] == "gate"
          and runs[-1]["checkout_key"] == lane_store.checkout_key(repo),
          f"a gate run is logged with its exit and working tree for the lane log ({runs[-1:]})")

    # An early stop left checks unrun. The stand-in gate reports one and still exits 0, the worst case: the
    # report alone must make the run a failure, whatever the exit code says.
    quiet_run(repo, "gate", OK_CMD)
    stops_early = [PY, "-c", "import os; open(os.environ['FLEET_GATE_EARLY_STOP'], 'w').write('2 fast units failed: a, b')"]
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        code, line = ge.run(repo, "gate", stops_early, units=True)
    check(code == 1 and "exit=1" in line and "result=failed,early_stop" in line,
          f"early stop: the run fails and its evidence line says why, though the command exited 0 ({code}, {line})")
    evidence_file = ge.git_path(repo, ge.EVIDENCE_NAME)
    record = ge._load(evidence_file).get("gate") or {}
    check(record.get("exit") == 1 and record.get("early_stop") == "2 fast units failed: a, b",
          f"early stop: the record is a failure carrying the early-stop reason ({record})")
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ge.main(["check", "--label", "gate", "--repo", str(repo)])
    check(code == 1 and out.getvalue().strip() == "MISSING" and "early stop" in err.getvalue() and "a, b" in err.getvalue(),
          f"early stop: the check /issue-finish asks refuses it on the very same tree and says why ({out.getvalue()!r} {err.getvalue()!r})")
    ge._store(evidence_file, {"gate": {**record, "exit": 0}})
    check(ge.check(repo, "gate")[0] == "MISSING", "early stop: a record marked early stop is refused even with exit 0")

    quiet_run(repo, "gate", OK_CMD)
    code, line = quiet_run(repo, "gate", [PY, "-c", "open('mid.txt','w').write('x')"])
    check(code == 0 and line.startswith("EVIDENCE=not_recorded") and "mid.txt" in line,
          f"a tree that changes mid-run is not recorded, naming the path ({line})")
    (repo / "mid.txt").unlink()
    check(ge.check(repo, "gate")[0] == "MISSING",
          "the unrecordable run also dropped the earlier pass -- no stale FRESH left behind")

    # A linked worktree: `.git` is a file, the index and evidence are per worktree.
    wt = tmp / "repo-wt"
    git(repo, "worktree", "add", "-q", "-b", "side", str(wt))
    check((wt / ".git").is_file(), "fixture: the linked worktree's .git is a file")
    wt_index = index_bytes(wt)
    quiet_run(wt, "gate", OK_CMD)
    check(ge.check(wt, "gate")[0] == "FRESH", "worktree: record + check -> FRESH")
    check(index_bytes(wt) == wt_index, "worktree: its real index is byte-identical afterwards")
    (wt / "a.txt").write_text("wt edit\n", encoding="utf-8")
    check(ge.check(wt, "gate")[0] == "STALE", "worktree: an edit -> STALE")
    check(ge.check(repo, "gate")[0] == "MISSING", "worktree evidence does not leak into the primary")

    # The gate's own output must reach the caller: under CREATE_NO_WINDOW a
    # child spawned without explicit handles printed nothing at all.
    cli = subprocess.run(
        [PY, str(REPO / "skills" / "_lib" / "gate_evidence.py"), "run", "--label", "cli",
         "--repo", str(repo), "--", PY, "-c",
         f"import sys; print('GATE-OUT'); print({MAC_LINE!r}); print('GATE-ERR', file=sys.stderr)"],
        capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW,
    )
    check(cli.returncode == 0 and "GATE-OUT" in cli.stdout and "GATE-ERR" in cli.stderr,
          f"run CLI: the command's stdout/stderr reach the caller (out={cli.stdout!r} err={cli.stderr!r})")
    check(MAC_LINE in cli.stdout and MAC_REPORT in cli.stderr,
          f"run CLI: the Mac nightly line passes through and is read from a real child (err={cli.stderr!r})")
    check(cli.stdout.strip().splitlines()[-1].startswith("EVIDENCE=recorded label=cli"),
          "run CLI: the EVIDENCE line comes last, after the command's output")

    # fleet-config#1915: a red record is a failing run on a tree that is NOT the current (fix) tree.
    red_repo = init_repo(empty_commit=False)
    try:
        (red_repo / "t.txt").write_text("with the test, without the fix\n", encoding="utf-8")
        git(red_repo, "add", "-A")
        git(red_repo, "commit", "-q", "-m", "init")
        check(ge.check_red(red_repo, "red")[0] == "MISSING", "red: no record -> MISSING")
        code, line = quiet_run(red_repo, "red", [PY, "-c", "import sys; sys.exit(1)"])
        check(code == 1 and line.startswith("EVIDENCE=recorded label=red exit=1"), f"a failing run is recorded too ({line})")
        state, detail = ge.check_red(red_repo, "red")
        check(state == "SAME_TREE" and "different tree" in detail, f"red: a failing run on the current tree -> SAME_TREE ({detail})")
        check(ge.check(red_repo, "red")[0] == "MISSING", "a red record is never a FRESH pass")
        (red_repo / "t.txt").write_text("with the fix\n", encoding="utf-8")
        check(ge.check_red(red_repo, "red")[0] == "RED", "red: the same record after the fix changed the tree -> RED")
        quiet_run(red_repo, "ok", OK_CMD)
        (red_repo / "t.txt").write_text("fixed again\n", encoding="utf-8")
        state, detail = ge.check_red(red_repo, "ok")
        check(state == "NOT_RED" and "exit 0" in detail, f"red: a passing record is not red ({detail})")
        quiet_run(red_repo, "nostart", [str(red_repo / "no-such-binary")])
        (red_repo / "t.txt").write_text("fixed a third time\n", encoding="utf-8")
        check(ge.check_red(red_repo, "nostart")[0] == "NOT_RED", "red: a command that never started (127) is not red")
        evidence = ge.git_path(red_repo, ge.EVIDENCE_NAME)
        evidence.write_text("{not json", encoding="utf-8")
        check(ge.check_red(red_repo, "red")[0] == "MISSING", "red: an unparseable evidence file reads as no record, never RED")
        evidence.write_text('{"red": {"exit": "1", "wtree": "abc"}}', encoding="utf-8")
        check(ge.check_red(red_repo, "red")[0] == "NOT_RED", "red: a non-integer exit is not red")
        not_a_repo = tmp / "not-a-repo-2"
        not_a_repo.mkdir()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = ge.main(["check-red", "--label", "red", "--repo", str(not_a_repo)])
        check(code == 2 and out.getvalue().strip() == "UNKNOWN", "check-red CLI: UNKNOWN exits 2")
    finally:
        remove_dir(red_repo)

    # fleet-config#2296: the state machine behind the MAC_NIGHTLY line. Git and the gate child are stubbed so these
    # cases add no process spawn; the real child's output passing through the reader is the `run CLI` case above.
    check(ge.mac_nightly_paths(f"[ratchet]\r\n{MAC_LINE}\r\nGATE-RESULT: PASS\r\n") == MAC_PATHS,
          "mac: the line yields its probe paths")
    check(ge.mac_nightly_paths("GATE-RESULT: PASS\ndocs mention `MAC_NIGHTLY: unverified (...)` mid-line\n") == [],
          "mac: a log without the line yields nothing, and a mid-line mention is not the line")
    check(ge.mac_nightly_paths("MAC_NIGHTLY: unverified (reworded upstream)") == ["reworded upstream"],
          "mac: a reworded detail is kept whole, never read as silence")

    mac_dir = tmp / "mac"
    mac_dir.mkdir()
    toml = mac_dir / ".fleet.toml"
    toml.write_text("[probe_fake_ratchet]\nenabled = true\n", encoding="utf-8")
    now = {"tree": "t1"}
    toplevel = subprocess.CompletedProcess(["git"], 0, stdout=f"{mac_dir}\n", stderr="")

    def gate_saying(output: str, code: int = 0, complete: bool = True, moves_tree: bool = False) -> None:
        def child(*_args):
            if moves_tree:
                now["tree"] = "moved"
            return code, ge.mac_nightly_paths(output), complete
        with mock.patch.object(ge, "_run_gate", child):
            quiet_run(mac_dir, "gate", OK_CMD)

    def state() -> str:
        return ge.mac_nightly_state(mac_dir)[0]

    with mock.patch.object(ge, "git_path", lambda _repo, name: mac_dir / name), \
         mock.patch.object(ge, "tree_hash", lambda _repo: (now["tree"], "")), \
         mock.patch.object(ge, "run_git", return_value=toplevel):
        got = ge.mac_nightly_state(mac_dir)
        check(got[:2] == ("unknown", []) and "gate" in got[2], f"mac: an adopting repo with no run read is unknown ({got})")
        gate_saying(MAC_LINE)
        check(ge.mac_nightly_state(mac_dir) == ("unverified", MAC_PATHS, ""),
              "mac: a gate that printed the line leaves unverified with its paths")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = ge.main(["mac-nightly", "--repo", str(mac_dir)])
        check(code == 0 and out.getvalue().split("\n")[:2] == ["MAC_NIGHTLY=unverified", MAC_REPORT],
              f"mac-nightly CLI: the state then the report line ({out.getvalue()!r})")
        gate_saying("GATE-RESULT: PASS\n")
        check(ge.mac_nightly_state(mac_dir) == ("none", [], ""), "mac: a passing gate without the line yields no state")
        now["tree"] = "t2"
        check(state() == "unknown", "mac: silence about another tree is unknown")
        gate_saying("", code=3)
        check(state() == "unknown", "mac: silence from a failed run is unknown")
        gate_saying("", complete=False)
        check(state() == "unknown", "mac: silence from output not read to its end is unknown")
        gate_saying(MAC_LINE, moves_tree=True)
        check(state() == "unverified" and "gate" not in ge._load(mac_dir / ge.EVIDENCE_NAME),
              "mac: the line survives a run whose pass is not recorded")
        toml.write_text("not = [toml", encoding="utf-8")
        check(ge.mac_nightly_state(mac_dir, "never-run")[0] == "unknown", "mac: an unreadable .fleet.toml is unknown, not none")
        toml.unlink()
        check(ge.mac_nightly_state(mac_dir, "never-run") == ("none", [], ""),
              "mac: a repo that does not enable the ratchet claims nothing")

    plain = tmp / "not-a-repo"
    plain.mkdir()
    state, detail = ge.check(plain, "gate")
    check(state == "UNKNOWN", f"not a git tree -> UNKNOWN, its own state ({detail})")

    # CLI wiring: exactly one word on stdout, exit codes per state.
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = ge.main(["check", "--label", "gate", "--repo", str(plain)])
    check(code == 2 and out.getvalue().strip() == "UNKNOWN", "check CLI: UNKNOWN exits 2")
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = ge.main(["check", "--label", "gate", "--repo", str(wt)])
    check(code == 1 and out.getvalue().strip() == "STALE", "check CLI: STALE exits 1, one word on stdout")
finally:
    remove_dir(tmp)
    remove_dir(repo)

_h.report_and_exit("test_gate_evidence")
