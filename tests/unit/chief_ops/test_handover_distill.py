"""The chief's handover distill: archive, current-state file, and what a session start is handed.

Drives `.claude/skills/handover-distill/distill.py` with a stub model and clock over a temp
state folder, and reads the result back through the real SessionStart hook's own function,
so the writer and the reader are held to one contract. No hub, no live state.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/chief_ops/test_handover_distill.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

from _suite import REPO, _h, check  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

sys.path.insert(0, str(REPO / ".claude" / "skills" / "handover-distill"))
import chief_handover_sessionstart as hook  # noqa: E402
import distill as d  # noqa: E402

NOW = 1_800_000_000.0
OLD = NOW - d.QUIET_SECONDS - 60


def reply(*items: str) -> str:
    return "\n\n".join(f"{name}\n- {item}" for name, item in zip(d.SECTIONS, (*items, "a", "b", "c", "d")))


def make_state(root: Path, name: str, log: bytes = b"## 1\r\nlane x \xc3\xa9\r\n") -> Path:
    state = root / name
    state.mkdir()
    write_log(state, log)
    return state


def write_log(state: Path, data: bytes, mtime: float = OLD) -> None:
    path = state / d.LOG_FILENAME
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))


def run(state: Path, *answers: str, **over) -> "tuple[int, str, list]":
    prompts: list = []
    queue = list(answers or (reply(),))

    def ask(prompt: str, _model: str) -> str:
        prompts.append(prompt)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    code, line = d.distill(state, now=NOW, ask=ask, **over)
    return code, line, prompts


def files(state: Path) -> set:
    return {p.relative_to(state).as_posix() for p in state.rglob("*") if p.is_file()}


def handed(state: Path) -> str:
    return hook.handover_context(state / d.LOG_FILENAME) or ""


def pass_cases(root: Path) -> None:
    log = b"## 1\r\nlane x \xc3\xa9 \xff\r\n" * 3
    state = make_state(root, "pass", log)
    code, line, prompts = run(state)
    archives = sorted((state / d.ARCHIVE_DIRNAME).iterdir())
    check(code == 0 and "HANDOVER_DISTILL=done" in line, f"a quiet chief: the pass runs ({line})")
    check(len(archives) == 1 and d._sha(archives[0].read_bytes()) == d._sha(log), "the archive is byte-identical")
    check((state / d.LOG_FILENAME).read_bytes() == log, "the live log is byte-unchanged")
    text = (state / d.CURRENT_FILENAME).read_text(encoding="utf-8")
    check(all(name in text for name in d.SECTIONS), "the current state has the four sections")
    check("Live data" in text.split("##")[0] and "wins" in text.split("##")[0], "its top says live data wins")
    side = json.loads((state / d.SIDECAR_FILENAME).read_text(encoding="utf-8"))
    check(side["offset"] == len(log) and (state / side["archive"]) == archives[0], "the sidecar names offset and archive")
    check(not [f for f in files(state) if f.endswith(".tmp")], "no temporary is left behind")

    code, line, prompts = run(state)
    check(code == 0 and "nothing" in line and not prompts, "nothing appended: no model call")
    write_log(state, log + b"NEWER\n")
    code, line, prompts = run(state, reply("folded"))
    check("NEWER" in prompts[0] and "lane x" not in prompts[0] and "- a" in prompts[0],
          "the next pass folds only the appended text into the previous state")
    check(len(list((state / d.ARCHIVE_DIRNAME).iterdir())) == 2 and archives[0].read_bytes() == log,
          "a second pass on the same day never overwrites an archive")
    write_log(state, b"rewritten\n")
    _c, _l, prompts = run(state)
    check("rewritten" in prompts[0] and "- folded" in prompts[0], "a rewritten log is re-read whole, keeping the old state")

    state = make_state(root, "long", b"x" * (d.CHUNK_CHARS + 10))
    code, line, prompts = run(state)
    check(len(prompts) == 2 and sum(p.count("x" * 10) for p in prompts) > 0 and "parts=2" in line,
          "a long log is folded over several calls")


def refusal_cases(root: Path) -> None:
    state = make_state(root, "refused")
    for label, bad in (("missing section", "## In-flight lanes\n- a"), ("overlong", reply("y" * d.BODY_MAX_CHARS)),
                       ("out of order", "\n".join(reversed(d.SECTIONS)))):
        code, line, prompts = run(state, bad)
        check(code == 1 and "failed" in line and len(prompts) == 3, f"{label}: asked three times, then failed ({line})")
        check(files(state) == {d.LOG_FILENAME}, f"{label}: nothing is published or archived")
    code, _line, prompts = run(state, "nonsense", reply())
    check(code == 0 and len(prompts) == 2, "a corrected second answer is published")

    for over in (d.BODY_MAX_CHARS // 100, d.BODY_MAX_CHARS // 10):
        long = reply("y" * (d.BODY_MAX_CHARS + over - len(reply(""))))
        state = make_state(root, f"over_{over}")
        code, line, prompts = run(state, long, reply("short"))
        check(code == 0 and len(prompts) == 2, f"{over} over the cap: the retry publishes ({line})")
        check(f"cut at least {len(long) - d.BODY_TARGET_CHARS} characters" in prompts[1] and long in prompts[1],
              f"{over} over the cap: the retry sends the answer back with the size of the cut")
        state = make_state(root, f"twice_{over}")
        code, line, prompts = run(state, long, long, reply("short"))
        check(code == 0 and f"at most {d.RETRY_TARGETS[1]} characters" in prompts[2],
              f"{over} over twice: the third ask is stricter ({line})")

    state = make_state(root, "late_fail", b"x" * (d.CHUNK_CHARS + 10))
    code, line, _prompts = run(state, reply(), "nonsense")
    check(code == 1 and files(state) == {d.LOG_FILENAME}, f"a failed last fold leaves no archive ({line})")

    state = make_state(root, "raced")

    def racing(_prompt: str, _model: str) -> str:
        (state / d.SIDECAR_FILENAME).write_text("{}", encoding="utf-8")
        return reply()

    code, line = d.distill(state, now=NOW, ask=racing)
    check(code == 3 and "another pass published first" in line and not (state / d.CURRENT_FILENAME).exists()
          and not (state / d.ARCHIVE_DIRNAME).exists(), "a pass that lost the race publishes and archives nothing")
    state = make_state(root, "unreadable_current")
    (state / d.CURRENT_FILENAME).write_bytes(b"\xff\xfe\xff")
    code, line, prompts = run(state)
    check(code == 1 and not prompts and (state / d.CURRENT_FILENAME).read_bytes() == b"\xff\xfe\xff",
          "an unreadable current state is never written over")
    code, line = d.distill(REPO / "skills" / "state-here", now=NOW, ask=lambda *_a: reply())
    check(code == 1 and "code folder" in line and not (REPO / "skills" / "state-here").exists(),
          "a state folder inside the code tree is refused")


def busy_cases(root: Path) -> None:
    def outcome(name: str, setup) -> "tuple[int, str]":
        state = make_state(root, name)
        setup(state)
        before = files(state)
        code, line, prompts = run(state)
        if code == 3:
            check(not prompts and files(state) == before, f"{name}: a skip writes nothing")
        return code, line

    def plan(doc) -> "object":
        return lambda s: (s / "chief-plan.json").write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")

    def marker(row) -> "object":
        def setup(s: Path) -> None:
            (s / "gate-inflight").mkdir()
            (s / "gate-inflight" / "1.json").write_text(row if isinstance(row, str) else json.dumps(row), encoding="utf-8")
        return setup

    busy, unknown = "skipped: chief busy", "skipped: chief state unknown"
    for name, setup, want in (
        ("fresh_log", lambda s: write_log(s, b"x", NOW - 30), busy),
        ("lane_gate", plan({"lanes": [{"repo": "r", "status": "gate"}]}), busy),
        ("queue_gate", plan({"queue": [{"repo": "r", "status": "gate"}]}), busy),
        ("bad_plan", plan("{not json"), unknown),
        ("odd_plan", plan({"lanes": ["text"]}), unknown),
        ("live_gate", marker({"pid": os.getpid(), "repo": "E:/r", "label": "gate"}), busy),
        ("bad_marker", marker("{"), unknown),
    ):
        code, line = outcome(name, setup)
        check(code == 3 and want in line, f"{name}: {want} ({line})")
    for name, setup in (("idle_plan", plan({"lanes": [{"repo": "r", "status": "building"}]})),
                        ("no_plan", lambda s: None)):
        code, line = outcome(name, setup)
        check(code == 0 and "done" in line, f"{name}: the pass runs ({line})")


def injection_cases(root: Path) -> None:
    log = b"OLDLINE\n" * 3000
    state = make_state(root, "inject", log)
    check("no distilled current state yet" in handed(state) and "OLDLINE" in handed(state),
          "no current state: the log's tail, and the text says so")
    run(state, reply("CURRENTLANE"))
    write_log(state, log + b"NEWLINE\n")
    out = handed(state)
    check("CURRENTLANE" in out and "NEWLINE" in out and "OLDLINE" not in out,
          "the current state plus only what the log gained")
    check(f"Source: {d.CURRENT_FILENAME}" in out and d.ARCHIVE_DIRNAME in out, "it names its source and the archive")
    write_log(state, log + b"z" * 50_000 + b"LASTLINE\n")
    out = handed(state)
    check("LASTLINE" in out and "CURRENTLANE" in out and "not shown" in out
          and len(out) < hook.MAX_INLINE_CHARS + 1200, "a long addition is bounded, newest kept, and says so")
    good = {name: (state / name).read_bytes() for name in (d.CURRENT_FILENAME, d.SIDECAR_FILENAME)}
    for label, name, data, want in (
        ("bad sidecar", d.SIDECAR_FILENAME, b"{", "unknown"),
        ("sidecar of another shape", d.SIDECAR_FILENAME, b'{"version": 9}', "unknown"),
        ("undecodable current state", d.CURRENT_FILENAME, b"\xff\xff", "unknown"),
        ("overlong current state", d.CURRENT_FILENAME, b"q" * (d.CURRENT_MAX_CHARS + 1), "not used"),
    ):
        (state / name).write_bytes(data)
        out = handed(state)
        check(want in out and "LASTLINE" in out and "CURRENTLANE" not in out, f"{label}: falls back, naming it")
        (state / name).write_bytes(good[name])
    write_log(state, b"REWRITTEN " * 5000)
    check("rewritten since" in handed(state), "a rewritten log falls back to its own tail")
    log_path = state / d.LOG_FILENAME
    log_path.unlink()
    check(handed(state) == "", "no log: nothing is handed over")
    log_path.mkdir()
    check("could not be read" in handed(state), "an unreadable log is its own state")
    pinned = ("CURRENT_FILENAME", "SIDECAR_FILENAME", "SIDECAR_VERSION", "CURRENT_MAX_CHARS")
    check(all(getattr(hook, n) == getattr(d, n) for n in pinned), "hook and distill agree on names and limits")


def atomic_case(root: Path) -> None:
    """A reader that polls through many publishes only ever sees a whole file.

    On Windows a replace can lose to the reader's open handle past its retries; that publish then
    raises and writes nothing, which is the outcome `distill` reports as failed.
    """
    state = make_state(root, "atomic")
    stop, started, torn, published = threading.Event(), threading.Event(), [], []

    def reader() -> None:
        while not stop.is_set():
            try:
                text = (state / d.CURRENT_FILENAME).read_text(encoding="utf-8")
            except OSError:
                continue  # not written yet, or Windows is mid-replace: no content was seen
            finally:
                started.set()
            if not text.endswith("END\n"):
                torn.append(len(text))

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        check(started.wait(30), "the reader started")
        body = reply("v" * 4000) + "\nEND"
        for number in range(40):
            before = d._read_text(state / d.SIDECAR_FILENAME)
            try:
                published.append(d.publish(state, body, b"x" * number, "2026-11-30", before, "2026-11-30T00:00:00Z"))
            except PermissionError:
                continue
    finally:
        stop.set()
        thread.join(30)
    check(published and all(published), "the publishes went through beside a polling reader")
    check(not torn and not thread.is_alive(), f"no reader saw a partial file ({torn[:3]})")


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="handover_distill_"))
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            for case in (pass_cases, refusal_cases, busy_cases, injection_cases, atomic_case):
                case(root)
    finally:
        remove_dir(root)
    _h.report_and_exit("test_handover_distill")


if __name__ == "__main__":
    main()
