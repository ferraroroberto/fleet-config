"""Unit tests for skills/_lib/agy_rules/rules.py: the split of global-CLAUDE.md into the two agy global-rules
files, the size guard, and the sync/check/remove legs -- all against a temp home, never ~/.gemini.

Run: the repo `.venv` Python on `tests/unit/agy_rules/test_agy_rules.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from agy_rules import rules as ar  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402

_h = CheckHarness()
check = _h.check
REAL_TEXT = "real source\n"


def body(part: str, index: int) -> str:
    """A generated file without its header line and the blank line after it."""
    head = ar._header(index, 2)
    assert part.startswith(head), part[:80]
    return part[len(head):]


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = ar.main(list(argv))
    return code, out.getvalue()


# ---- the real source: lossless split, under the size guard, whole tail reaches the second file ----

source = (REPO / ar.SOURCE_NAME).read_text(encoding="utf-8").replace("\r\n", "\n")
parts = ar.render_parts(source)
check(len(parts) == 2, f"two parts, got {len(parts)}")
check(body(parts[0], 1) + body(parts[1], 2) == source, "the two parts joined are the source, byte for byte")
check(body(parts[1], 2).startswith("## "), "the second part starts at a `## ` heading")
check(not ar.size_problems(parts),
      f"each part is under {ar.WARN_BYTES} bytes (agy cuts a file at {ar.CAP_BYTES}); sizes {[len(p.encode()) for p in parts]}"
      f" -- trim {ar.SOURCE_NAME}, the installed files would be truncated")
last_line = source.rstrip("\n").splitlines()[-1]
check(last_line in parts[1], "the last line of the source is in the second file, so it is not in a truncated tail")
check(len(source.encode()) > ar.CAP_BYTES, "the source alone is over the cap -- the reason it is split at all")

# ---- the split rule on small synthetic input ----

doc = "# T\n\nintro\n\n## A\n" + "a\n" * 10 + "```\n## not a heading\n```\n## B\n" + "b\n" * 10 + "## C\n" + "c\n" * 30
synthetic = ar.render_parts(doc)
check(body(synthetic[0], 1) + body(synthetic[1], 2) == doc, "a synthetic document splits losslessly")
check(body(synthetic[1], 2).startswith("## C\n") or body(synthetic[1], 2).startswith("## B\n"),
      "a heading inside a code fence is never the split point")
check("## not a heading" in body(synthetic[0], 1) + body(synthetic[1], 2), "fenced text is kept")
crlf = ar.render_parts(doc.replace("\n", "\r\n"))
check(crlf == synthetic, "a CRLF source renders the same bytes as an LF one")
try:
    ar.render_parts("# only a title\n\n## one section\n")
    check(False, "a document with a single section has no split point and must raise")
except ValueError:
    pass

# ---- sync / check / remove against a temp home ----

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    src = root / "src.md"
    src.write_text(doc, encoding="utf-8")
    gem = root / "home" / ".gemini"
    first, second = gem / "GEMINI.md", gem / "AGENTS.md"

    code, out = run("check", "--home", str(gem), "--source", str(src))
    check(code == 3 and out.count("DRIFT") == 2 and not gem.exists(), f"check on an empty home reports DRIFT and writes nothing: {out}")

    code, out = run("sync", "--home", str(gem), "--source", str(src))
    check(code == 0 and out.count("INSTALL") == 2 and first.exists() and second.exists(), f"sync writes both files: {out}")
    check(first.read_text(encoding="utf-8") == synthetic[0] and second.read_text(encoding="utf-8") == synthetic[1],
          "the written files are exactly the rendered parts")

    code, out = run("sync", "--home", str(gem), "--source", str(src))
    check(code == 0 and out.count("OK ") == 2 and "INSTALL" not in out, f"a second sync changes nothing: {out}")
    code, _ = run("check", "--home", str(gem), "--source", str(src))
    check(code == 0, "check passes once synced")

    second.write_bytes(second.read_bytes().replace(b"\n", b"\r\n"))
    code, out = run("check", "--home", str(gem), "--source", str(src))
    check(code == 0, f"CRLF line endings in an installed file are not drift: {out}")

    src.write_text(doc + "## D\nmore\n", encoding="utf-8")
    code, out = run("check", "--home", str(gem), "--source", str(src))
    check(code == 3 and "DRIFT" in out, f"an installed part that no longer matches the source is DRIFT: {out}")
    code, out = run("sync", "--home", str(gem), "--source", str(src))
    check(code == 0 and "INSTALL" in out, f"sync refreshes a stale generated file: {out}")

    first.write_bytes(b"")
    code, out = run("sync", "--home", str(gem), "--source", str(src))
    check(code == 0 and first.read_text(encoding="utf-8").startswith(ar.MARKER), f"an empty file is replaced: {out}")

    first.write_text("my own rules\n", encoding="utf-8")
    code, out = run("sync", "--home", str(gem), "--source", str(src))
    check(code == 3 and "BLOCKED" in out and first.read_text(encoding="utf-8") == "my own rules\n",
          f"a file with other content is BLOCKED and untouched: {out}")
    code, out = run("remove", "--home", str(gem))
    check(first.exists() and not second.exists() and "SKIP" in out and "REMOVED" in out,
          f"remove deletes only the generated file: {out}")

    # A real link when this account may create one; otherwise the same file reports itself as a link.
    link_home = root / "linkhome"
    link_home.mkdir()
    target = root / "real.md"
    target.write_text(REAL_TEXT, encoding="utf-8")
    linked = link_home / "GEMINI.md"
    real_is_symlink = Path.is_symlink
    try:
        os.symlink(target, linked)
    except OSError:
        shutil.copyfile(target, linked)
        Path.is_symlink = lambda self: self == linked or real_is_symlink(self)  # type: ignore[method-assign]
    try:
        code, out = run("sync", "--home", str(link_home), "--source", str(src))
    finally:
        Path.is_symlink = real_is_symlink  # type: ignore[method-assign]
    check(code == 3 and "BLOCKED" in out and target.read_text(encoding="utf-8") == REAL_TEXT
          and linked.read_text(encoding="utf-8") == REAL_TEXT,
          f"a link is BLOCKED and never written through: {out}")

    huge = root / "huge.md"
    huge.write_text("# T\n\n## A\n" + "x" * 30_000 + "\n## B\n" + "y" * 30_000 + "\n", encoding="utf-8")
    code, out = run("sync", "--home", str(root / "bighome"), "--source", str(huge))
    check(code == 3 and "TOO-BIG" in out and not (root / "bighome").exists(), f"an oversized part writes nothing: {out}")

_h.report_and_exit("test_agy_rules")
