"""Unit tests for skills/_lib/glossary_check/cli.py.

Throwaway repo folders with made-up glossary words, so no real term is asserted
and the glossary ratchet has nothing to count here.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/unit/repo/test_glossary_check.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from glossary_check import cli  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check


def run(root: Path, text_file: Path) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(["--repo", str(root), "--text-file", str(text_file)])
    return code, out.getvalue()


tmp = Path(tempfile.mkdtemp(prefix="glossary-check-"))
try:
    app = tmp / "app"
    (app / "docs").mkdir(parents=True)
    (app / "docs" / "fleet-glossary.md").write_text(
        "**Sprocket**: A shared part.\\\n_Avoid_: cog wheel\n", encoding="utf-8")
    (app / "GLOSSARY.md").write_text(
        "**Widget pane**: The panel that shows one widget.\\\n_Avoid_: gizmo panel\n"
        "<!-- **Ghost**: Hidden.\\\n_Avoid_: phantom box -->\n", encoding="utf-8")
    text = tmp / "idea.txt"

    text.write_text("Fix the GizmoPanel.\nThe cog_wheel and gizmo panels are slow.\nphantom box\n", encoding="utf-8")
    code, out = run(app, text)
    check(code == 0 and out.endswith("GLOSSARY=flagged\n"), f"avoided words flag the text, got {code}: {out}")
    check("AVOIDED=GizmoPanel USE=Widget pane LINES=1,2" in out,
          f"every casing and the plural count as one word, from the repo glossary, got {out}")
    check("AVOIDED=cog_wheel USE=Sprocket LINES=2" in out, f"the fleet glossary's words are flagged, got {out}")
    check("phantom" not in out, "a commented-out entry avoids nothing")

    text.write_text("The Widget pane and the Sprocket are fine.\n", encoding="utf-8")
    code, out = run(app, text)
    check(code == 0 and "AVOIDED=" not in out and out.endswith("GLOSSARY=clear\n"), f"the terms pass, got {out}")

    (app / ".fleet.toml").write_text(
        '[glossary_ratchet]\nenabled = true\nglossary = "docs/words.md"\n', encoding="utf-8")
    (app / "docs" / "words.md").write_text("**Dial**: A knob.\\\n_Avoid_: twiddler\n", encoding="utf-8")
    text.write_text("twiddler\n", encoding="utf-8")
    check("AVOIDED=twiddler USE=Dial" in run(app, text)[1], "the configured glossary path is honoured")

    bare = tmp / "bare"
    bare.mkdir()
    code, out = run(bare, text)
    check(f"FLEET_GLOSSARY={cli.HOME_REPO / 'docs' / 'fleet-glossary.md'}" in out and "REPO_GLOSSARY=none" in out,
          f"a repo with no glossaries is read against this repo's fleet copy, got {out}")
    check(code == 0, "a repo with no glossaries is still checked")

    code, out = run(app, tmp / "absent.txt")
    check(code == 3 and "GLOSSARY=unknown" in out, f"an unreadable text is unknown, never clear, got {code}: {out}")
    code, out = run(tmp / "nowhere", text)
    check(code == 3 and "GLOSSARY=unknown" in out, f"a missing repo is unknown, got {code}: {out}")
    (app / "docs" / "words.md").write_bytes(b"\xff\x00\x00bad")
    code, out = run(app, text)
    check(code == 3 and "GLOSSARY=unknown" in out, f"an unreadable glossary is unknown, got {code}: {out}")
finally:
    remove_dir(tmp)

_h.report_and_exit("test_glossary_check")
