"""Unit tests for skills/_lib/screen_files.py, the `/screen` skill's file list (fleet-config#2803).

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/repo/test_screen_files.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import screen_files as sf  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402

_h = CheckHarness()
check = _h.check


def run(spec: str, toml: Path) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = sf.main([spec, "--config", str(toml)])
    return code, out.getvalue()


with tempfile.TemporaryDirectory(prefix="screen_files_") as raw:
    tmp = Path(raw)
    toml = tmp / "projects.toml"
    for body, label in (('[global]\n', "a missing key"),
                        ('[global]\nscreenshot_dir = "<your-folder>"\n', "a placeholder")):
        toml.write_text(body, encoding="utf-8")
        code, out = run("1", toml)
        check(code == sf.EXIT_NOT_CONFIGURED and "not configured" in out,
              f"{label} reports not configured, got {code} {out!r}")

    shots = tmp / "shots"
    toml.write_text(f'[global]\nscreenshot_dir = "{shots.as_posix()}"\n', encoding="utf-8")
    code, out = run("1", toml)
    check(code == sf.EXIT_NO_FOLDER, f"an absent folder is its own state, got {code} {out!r}")

    shots.mkdir()
    now = 1_000_000.0
    for name, age in (("old.png", 900), ("mid.JPG", 120), ("new.webp", 10), ("note.txt", 1)):
        (shots / name).write_bytes(b"x")
        os.utime(shots / name, (now - age, now - age))
    check([p.name for p in sf.pick(shots, count=2)] == ["mid.JPG", "new.webp"],
          "the newest two images, oldest first, other files ignored")
    check([p.name for p in sf.pick(shots, minutes=5, now=now)] == ["mid.JPG", "new.webp"],
          "the minutes form takes only files inside the window")
    code, out = run("1", toml)
    check(code == 0 and out.strip().endswith("new.webp"), f"default lists the newest, got {out!r}")
    code, out = run("1m", toml)
    check(code == sf.EXIT_NO_FILES, f"nothing recent is its own state, got {code} {out!r}")

_h.report_and_exit("test_screen_files")
