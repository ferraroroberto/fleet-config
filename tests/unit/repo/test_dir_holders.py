"""Unit tests for skills/_lib/dir_holders.py (fleet-config#571).

The pure matching/exclusion logic is exercised against synthetic process
tables, then the real probe is driven end-to-end against a genuinely live
holder spawned from a throwaway directory -- the shape that matters, since the
whole point is a probe that works in a repo with no `tests/e2e/`, no Playwright
and no venv of its own.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/unit/repo/test_dir_holders.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import dir_holders as dh  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "acceptance"))
from shared import SKIP_EXIT  # noqa: E402

_h = CheckHarness()
check = _h.check


# ---- normalize / names_path: Windows path comparison ----

check(dh.normalize("E:/automation/Alpha-wt-1/") == "e:\\automation\\alpha-wt-1",
      "normalize: separators folded, case folded, trailing slash dropped")
check(dh.normalize("E:\\automation\\alpha-wt-1") == dh.normalize("e:/AUTOMATION/Alpha-wt-1"),
      "normalize: the two spellings of one path compare equal")

_key = dh.normalize("E:/automation/alpha-wt-1")
check(dh.names_path('"E:\\automation\\alpha-wt-1\\.venv\\Scripts\\python.exe" -m src.tts_server', _key),
      "names_path: a path *inside* the directory counts as naming it")
check(dh.names_path("python E:/automation/alpha-wt-1/run.py", _key),
      "names_path: forward-slash spelling in a command line still matches")
check(not dh.names_path("python E:\\automation\\alpha\\run.py", _key),
      "names_path: a sibling path that merely shares a prefix does not match")
check(not dh.names_path("python E:\\automation\\alpha-wt-15\\run.py", _key)
      and not dh.names_path("python E:\\automation\\alpha-wt-1.bak\\run.py", _key),
      "names_path: a numbered sibling (-wt-15) or a dotted suffix is not the directory")
check(dh.names_path("python E:\\automation\\alpha-wt-15\\run.py E:\\automation\\alpha-wt-1", _key)
      and dh.names_path('python "E:\\automation\\alpha-wt-1" x', _key),
      "names_path: a later boundary-clean mention, or a quoted bare path, still matches")
check(not dh.names_path(None, _key), "names_path: a missing command line is not a match")
check(not dh.names_path("", _key), "names_path: an empty command line is not a match")


# ---- ancestors: the probing tree never counts as a holder ----

_tree = [
    {"ProcessId": 1, "ParentProcessId": 0},
    {"ProcessId": 10, "ParentProcessId": 1},
    {"ProcessId": 20, "ParentProcessId": 10},
    {"ProcessId": 30, "ParentProcessId": 20},
    {"ProcessId": 99, "ParentProcessId": 1},
]
check(dh.ancestors(30, _tree) == {30, 20, 10, 1}, "ancestors: walks the whole chain up from a pid")
check(99 not in dh.ancestors(30, _tree), "ancestors: an unrelated branch is not an ancestor")
check(dh.ancestors(12345, _tree) == {12345}, "ancestors: an unknown pid is still excluded as itself")
# A malformed table must not spin forever.
check(dh.ancestors(7, [{"ProcessId": 7, "ParentProcessId": 8}, {"ProcessId": 8, "ParentProcessId": 7}]) == {7, 8},
      "ancestors: a parent cycle terminates instead of hanging")


# ---- holders_for: what counts, and what is excluded ----

_procs = [
    {"ProcessId": 100, "ParentProcessId": 1, "Name": "python.exe",
     "ExecutablePath": "E:\\automation\\alpha-wt-1\\.venv\\Scripts\\python.exe",
     "CommandLine": "python.exe -m src.tts_server"},
    {"ProcessId": 200, "ParentProcessId": 1, "Name": "node.exe",
     "ExecutablePath": "C:\\Program Files\\nodejs\\node.exe",
     "CommandLine": "node E:/automation/alpha-wt-1/tools/watch.js"},
    {"ProcessId": 300, "ParentProcessId": 1, "Name": "python.exe",
     "ExecutablePath": "C:\\Python\\python.exe", "CommandLine": "python -m http.server"},
    {"ProcessId": 400, "ParentProcessId": 1, "Name": "powershell.exe",
     "ExecutablePath": "", "CommandLine": "powershell -Command probe 'E:\\automation\\alpha-wt-1'"},
]
_found = dh.holders_for("E:/automation/alpha-wt-1", _procs)
check([h["pid"] for h in _found] == [100, 200, 400], "holders_for: matches on executable path AND command line")
check(all(h["pid"] != 300 for h in _found), "holders_for: an unrelated process is not a holder")

_found = dh.holders_for("E:/automation/alpha-wt-1", _procs, exclude={400})
check([h["pid"] for h in _found] == [100, 200], "holders_for: excluded pids (the probe's own tree) are dropped")
check(dh.holders_for("E:/automation/beta-wt-2", _procs) == [],
      "holders_for: a directory nobody names has no holders")
check(dh.holders_for("E:/automation/alpha-wt-1", [{"Name": "broken.exe"}]) == [],
      "holders_for: a row with no ProcessId is skipped, not a crash")
check(dh.holders_for("E:/automation/alpha-wt-1", []) == [],
      "holders_for: an empty process table yields no holders")


# ---- equivalent_spellings: the junctioned root under another drive letter (fleet-config#2198) ----


def _resolver(real_root):
    """A realpath stand-in: D:/E: are junctions of C:, everything else is itself."""
    def resolve(p):
        drive, rest = os.path.splitdrive(str(p))
        return (real_root + rest) if drive.upper() in {"C:", "D:", "E:"} else str(p)
    return resolve


_spell = dh.equivalent_spellings("E:\\automation\\app-wt-1", letters="CDEZ", realpath=_resolver("C:"))
check([dh.normalize(s) for s in _spell] ==
      ["e:\\automation\\app-wt-1", "c:\\automation\\app-wt-1", "d:\\automation\\app-wt-1"],
      f"equivalent_spellings: the given spelling first, then every drive that resolves to the same folder ({_spell})")
check(dh.equivalent_spellings("Z:\\elsewhere\\x", letters="CDEZ", realpath=_resolver("C:")) == ["Z:\\elsewhere\\x"],
      "equivalent_spellings: a folder no other drive resolves to has only its own spelling")
check(dh.equivalent_spellings("relative\\x", letters="CDE") == ["relative\\x"],
      "equivalent_spellings: a path with no drive has only its own spelling")
check(any(dh.names_path("python E:/automation/app-wt-1/run.py", dh.normalize(s)) for s in _spell),
      "equivalent_spellings: a command line in either spelling matches one of them")


_saved_snapshot, _saved_spellings = dh.snapshot, dh.equivalent_spellings
dh.snapshot = lambda: (_other_drive, None)
dh.equivalent_spellings = lambda p: ["E:/automation/app-wt-1", "C:/automation/app-wt-1"]
_other_drive = [
    {"ProcessId": 100, "Name": "tool.exe", "CommandLine": "tool.exe C:/automation/app-wt-1/run.py"},
    {"ProcessId": 50, "Name": "tool.exe", "CommandLine": "tool.exe E:/automation/app-wt-1 C:/automation/app-wt-1"},
]
try:
    _r = dh.probe("E:/automation/app-wt-1")
finally:
    dh.snapshot, dh.equivalent_spellings = _saved_snapshot, _saved_spellings
check(_r.status == "LIVE" and [h["pid"] for h in _r.holders] == [50, 100],
      f"probe: a holder under another drive spelling is LIVE, each pid once [{_r!r}]")


# ---- parse_table: the query's JSON, control characters included (fleet-config#991) ----
# PowerShell 5.1's ConvertTo-Json emits a raw control character in a command
# line unescaped; one such process anywhere on the machine made the whole probe
# UNKNOWN. Synthetic payloads only -- the real one depends on what is running.

_raw = ('{"self": 4242, "processes": [{"ProcessId": 100, "Name": "tool.exe", '
        '"CommandLine": "tool.exe --sep \t --esc \x1b[0m E:\\\\automation\\\\alpha-wt-1\\\\x"}]}')
_procs, _self, _why = dh.parse_table(_raw)
check(_why is None and _self == 4242 and _procs and "\x1b" in _procs[0]["CommandLine"],
      f"parse_table: a raw tab/ESC inside a command line still parses [why={_why!r}]")
check(_procs is not None and [h["pid"] for h in dh.holders_for("E:/automation/alpha-wt-1", _procs)] == [100],
      "parse_table: that process can still be named as a holder")
_procs, _self, _why = dh.parse_table('{"processes": [ {"ProcessId": ')
check(_procs is None and _why is not None and _why.startswith("unreadable output"),
      f"parse_table: truncated output is still unreadable, with its own reason [why={_why!r}]")
_procs, _self, _why = dh.parse_table('{"self": 1}')
check(_procs is None and _why == "no process list",
      "parse_table: valid JSON without a process list keeps its distinct reason")


# ---- UNKNOWN is its own state: a probe that cannot ask never says CLEAR ----
# Driven deterministically by pointing the query at an interpreter that does not
# exist -- the path a failed or unanswerable process-table query takes.

_saved_ps = dh.POWERSHELL
dh.POWERSHELL = str(REPO / "no-such-dir" / "powershell.exe")
try:
    _r = dh.probe(str(REPO))
finally:
    dh.POWERSHELL = _saved_ps
check(_r.status == "UNKNOWN" and _r.holders == [],
      "probe: a query that cannot run is UNKNOWN, never CLEAR" + f" [{_r!r}]")
check(bool(_r.reason) and "process-table query" in _r.reason,
      "probe: an UNKNOWN verdict names why it could not answer" + f" [{_r!r}]")


# ---- wait_for: a deadline or a dead holder is UNKNOWN, never CLEAR (fleet-config#2202) ----
# A fake probe and a fake clock, so the false CLEAR the live section hit once
# under load (a holder that died at launch, read CLEAR for the whole window) is
# reproduced with no spawn and no real delay.


class _FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def _scripted(*verdicts: str):
    """A probe returning each verdict in turn, then the last one forever."""
    seq = list(verdicts)
    calls = []

    def fake(path: str) -> dh.Probe:
        calls.append(path)
        status = seq[min(len(calls), len(seq)) - 1]
        return dh.Probe(status, [{"pid": 1}] if status == "LIVE" else [], None)
    return fake, calls


_clk = _FakeClock()
_fake, _calls = _scripted("CLEAR")
_r = dh.wait_for("X", "LIVE", timeout_s=17, probe_fn=_fake, clock=_clk, sleep=_clk.sleep)
check(_r.status == "UNKNOWN" and "still CLEAR after 17s waiting for LIVE" in (_r.reason or ""),
      f"wait_for: a window that ends still CLEAR is UNKNOWN, not CLEAR [{_r!r}]")
check(_clk.t >= 17 and len(_calls) > 1, "wait_for: it keeps probing until the deadline")

_clk = _FakeClock()
_fake, _calls = _scripted("CLEAR")
_r = dh.wait_for("X", "LIVE", timeout_s=17, alive=lambda: 3221225794,
                 probe_fn=_fake, clock=_clk, sleep=_clk.sleep)
check(_r.status == "UNKNOWN" and "exited (code 3221225794)" in (_r.reason or "") and len(_calls) == 1,
      f"wait_for: a holder that died before it was seen stops the wait as UNKNOWN, naming its exit code [{_r!r}]")

_clk = _FakeClock()
_fake, _calls = _scripted("CLEAR", "CLEAR", "LIVE")
_r = dh.wait_for("X", "LIVE", timeout_s=17, alive=lambda: None,
                 probe_fn=_fake, clock=_clk, sleep=_clk.sleep)
check(_r.status == "LIVE" and len(_calls) == 3 and _r.reason is None,
      f"wait_for: a holder that shows up late inside the window is LIVE [{_r!r}]")

_clk = _FakeClock()
_fake, _calls = _scripted("LIVE")
_r = dh.wait_for("X", "CLEAR", timeout_s=5, probe_fn=_fake, clock=_clk, sleep=_clk.sleep)
check(_r.status == "UNKNOWN" and _r.holders == [{"pid": 1}] and "still LIVE" in (_r.reason or ""),
      f"wait_for: a timed-out wait for CLEAR keeps the holders it saw [{_r!r}]")


# ---- the real probe, end to end ----


def _why(r: dh.Probe) -> str:
    """The probe's own verdict, appended to a failing live-probe message so a
    flake inside the full gate names its cause (fleet-config#952)."""
    return f" [status={r.status} reason={r.reason!r} holders={[h['pid'] for h in r.holders]}]"


def _expect(r: dh.Probe, want: str, msg: str) -> bool:
    """Three-state assertion on a live verdict (fleet-config#952).

    UNKNOWN means the process table could not be read -- the probe could not
    establish the fact, so it is recorded as a skip naming the probe's reason,
    never a pass and never a failure. A CLEAR/LIVE verdict that is the wrong
    one is a real bug and fails. Returns True only when the verdict is `want`.
    """
    if r.status == "UNKNOWN":
        _h.skip(f"{msg} -- NOT verified, the probe could not answer: {r.reason}")
        return False
    check(r.status == want, msg + _why(r))
    return r.status == want


_tmp = Path(tempfile.mkdtemp(prefix="dir_holders_"))
_holder = None
try:
    # Inert first: nothing alive names this directory.
    _r = dh.probe(str(_tmp))
    if _expect(_r, "CLEAR", "probe: an inert directory is CLEAR — this is what stops an empty shell halting a run"):
        check(_r.holders == [] and _r.reason is None,
              "probe: a CLEAR verdict carries no holders and no failure reason" + _why(_r))

    # The probe must not report *itself*: this test's own command line and the
    # PowerShell child's both name the path by construction.
    check(all(h["pid"] != os.getpid() for h in _r.holders),
          "probe: the probing process tree never counts as a holder")

    # Now a genuinely live holder, launched from a script inside the directory
    # — the local-llm-hub#475 shape (a worktree's own process still running).
    _script = _tmp / "holder.py"
    _script.write_text("import time\ntime.sleep(120)\n", encoding="utf-8")
    _holder = subprocess.Popen(
        [sys.executable, str(_script)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    # Win32_Process lists a process as soon as it exists, but under load the
    # holder itself can die at launch; the wait reports that as UNKNOWN.
    _r = dh.wait_for(str(_tmp), "LIVE", alive=_holder.poll)

    if _expect(_r, "LIVE", "probe: a live process naming the directory is LIVE, not CLEAR"):
        check(any(h["pid"] == _holder.pid for h in _r.holders),
              f"probe: the live holder is reported by pid (holder pid {_holder.pid})" + _why(_r))
        check(any(str(_tmp).lower().replace("/", "\\") in dh.normalize(h["cmdline"]) for h in _r.holders),
              "probe: the holder's command line is reported so a human can identify it" + _why(_r))

    # Once it exits, the same directory reads CLEAR again — an *exited* process
    # is not a holder, which is the whole zombie-shell point (fleet-config#534).
    _holder.terminate()
    _holder.wait(timeout=30)
    _r = dh.wait_for(str(_tmp), "CLEAR")
    _expect(_r, "CLEAR", "probe: after the holder exits the directory is CLEAR again")

    # The CLI contract the teardown brief actually invokes.
    _out = subprocess.run(
        [sys.executable, str(REPO / "skills" / "_lib" / "dir_holders.py"), "check", str(_tmp)],
        capture_output=True, text=True, creationflags=NO_WINDOW,
    )
    check(_out.returncode == 0, "check CLI: always exits 0 — it reports, it never blocks")
    _cli = " | ".join(_out.stdout.strip().splitlines())
    if "STATUS=UNKNOWN" in _out.stdout:
        check("REASON=" in _out.stdout, f"check CLI: an UNKNOWN verdict prints its REASON [stdout={_cli!r}]")
        _h.skip(f"check CLI: prints STATUS and a live count -- NOT verified, the probe could not answer [stdout={_cli!r}]")
    else:
        check("STATUS=CLEAR" in _out.stdout and "LIVE=0" in _out.stdout,
              f"check CLI: prints STATUS and a live count [stdout={_cli!r}]")
finally:
    if _holder is not None and _holder.poll() is None:
        _holder.kill()
    remove_dir(_tmp)


# ---- the teardown brief and SKILL.md must not require a repo-local tool ----
# Condition 4 was satisfiable in 4 of 14 fleet repos; in the other ten any
# leftover directory was guaranteed RESIDUE and guaranteed to halt the run.

_wf = (REPO / ".claude" / "workflows" / "cleanup-fleet-all.js").read_text(encoding="utf-8")
_skill = (REPO / ".claude" / "skills" / "cleanup-fleet-all" / "SKILL.md").read_text(encoding="utf-8")
for _label, _text in (("teardown prompt", _wf), ("SKILL.md", _skill)):
    check("dir_holders.py" in _text,
          f"{_label}: condition 4 uses the repo-agnostic live-holder probe")
    check("_browser_sweep.py --dry-run" not in _text,
          f"{_label}: a repo-local Playwright sweeper is no longer the required proof")
    check("STATUS=CLEAR" in _text and "STATUS=LIVE" in _text,
          f"{_label}: the probe's verdicts are named, so LIVE still means residue")
    check("fleet-config#571" in _text,
          f"{_label}: records why the repo-local requirement was dropped")

_h.report_and_exit("test_dir_holders", skip_code=SKIP_EXIT)
