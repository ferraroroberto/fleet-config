"""`chief_ops.py handover append`: the one writer of the chief's handover log.

Drives the real CLI (`co.main`) against a temp `CLAUDE_HOOKS_STATE_DIR`, never the live log. The
log's earlier bytes must survive every call, because the distill's offset and the SessionStart
hook's hash both trust them.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/chief_ops/test_handover_append.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

from _suite import REPO, _h, check, co  # noqa: E402

# isort: split
from chief import compact  # noqa: E402

sys.path.insert(0, str(REPO / ".claude" / "skills" / "handover-distill"))
import chief_handover_sessionstart as hook  # noqa: E402

LOG = "chief-handover.md"
EARLIER = "## 1\r\nlane x \xe9 parked, no trailing newline".encode("utf-8")


def run(state: Path, *argv: str) -> "tuple[int, str]":
    out = io.StringIO()
    with mock.patch.dict(os.environ, {"CLAUDE_HOOKS_STATE_DIR": str(state)}), contextlib.redirect_stdout(out):
        code = co.main(["handover", "append", *argv])
    return code, out.getvalue().strip()


def append_cases(root: Path) -> None:
    state = root / "state"
    state.mkdir()
    (state / LOG).write_bytes(EARLIER)

    code, line = run(state, "first checkpoint")
    data = (state / LOG).read_bytes()
    match = re.fullmatch(r"HANDOVER_APPENDED=(\d+)", line)
    check(code == 0 and match is not None, "append: a text argument exits 0 and prints HANDOVER_APPENDED=<bytes>")
    check(data.startswith(EARLIER), "append: every earlier byte is unchanged, even without a trailing newline")
    check(match is not None and int(match.group(1)) == len(data) - len(EARLIER),
          "append: the printed byte count is exactly what was added")
    added = data[len(EARLIER):].decode("utf-8")
    check(re.fullmatch(r"\n### \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\nfirst checkpoint\n", added) is not None,
          "append: one timestamped block, separated from the earlier text by a blank-line break")

    before = (state / LOG).read_bytes()
    long_block = root / "block.md"
    long_block.write_bytes("line one\r\nline two \u00e9\r\n\r\n".encode("utf-8"))
    code, line = run(state, "--file", str(long_block))
    after = (state / LOG).read_bytes()
    check(code == 0 and after.startswith(before) and after.endswith(b"\nline one\nline two \xc3\xa9\n"),
          "append: --file adds the file's text, CRLF folded and trailing blanks trimmed, earlier bytes intact")

    fresh = root / "fresh" / "nested"
    code, _ = run(fresh, "first ever")
    check(code == 0 and (fresh / LOG).read_text(encoding="utf-8").endswith("\nfirst ever\n"),
          "append: a missing state folder and log are created")


def refusal_cases(root: Path) -> None:
    state = root / "refusals"
    state.mkdir()
    (state / LOG).write_bytes(EARLIER)

    for label, argv in (("empty", ("",)), ("blank", ("  \r\n",)), ("none", ())):
        code, line = run(state, *argv)
        check(code == 1 and line == "HANDOVER_APPEND=failed reason=the text is empty",
              f"refusal: {label} text exits 1 and says why")
    code, line = run(state, "--file", str(root / "missing.md"))
    check(code == 1 and line.startswith("HANDOVER_APPEND=failed reason=cannot read "),
          "refusal: an unreadable --file exits 1 and names the cause")
    code, line = run(REPO / "hooks" / "no-such-state", "text")
    check(code == 1 and line.startswith("HANDOVER_APPEND=failed reason=ValueError")
          and not (REPO / "hooks" / "no-such-state").exists(),
          "refusal: a state folder under a code folder is refused and nothing is created")
    check((state / LOG).read_bytes() == EARLIER, "refusal: no refused call touched the log")


def reader_cases(root: Path) -> None:
    state = root / "readers"
    state.mkdir()
    (state / LOG).write_bytes(EARLIER)
    run(state, "kept")
    context = hook.handover_context(state / LOG) or ""
    check("kept" in context and "### " in context, "reader: the SessionStart hook hands back the appended block")

    stale = compact.self_compact_refusal(35, 30, 3600, 10)
    missing = compact.self_compact_refusal(35, 30, None, 10)
    plan = compact.self_compact_refusal(35, 30, 10, 3600)
    check(all(r and "handover append" in r for r in (stale, missing)),
          "refusal text: a stale or missing handover log names `handover append`")
    check(plan is not None and "handover append" not in plan, "refusal text: a stale plan does not name it")


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="handover_append_"))
    try:
        for case in (append_cases, refusal_cases, reader_cases):
            case(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    _h.report_and_exit("test_handover_append")


if __name__ == "__main__":
    main()
