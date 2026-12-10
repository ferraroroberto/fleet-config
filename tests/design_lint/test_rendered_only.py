"""design_lint reports only what the app renders (fleet-config#2537): unserved `docs/` and
test pages, console arguments, an inline body Cancel, and accepted entries across files.

Run: `.venv/Scripts/python.exe tests/design_lint/test_rendered_only.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
from pathlib import Path

from _suite import _h, check  # noqa: E402

# isort: split
import design_lint as dl  # noqa: E402
from design_lint import files as lint_files  # noqa: E402
from design_lint.accepted import apply_accepted  # noqa: E402
from design_lint_support import GOOD_CSS, run_contracts  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

PAGE = '<span>\U0001F389</span><button>→</button>'


def _no_git(*_args, **_kwargs):
    raise OSError("a throwaway tree is not a repo")


# the fixture trees are walked directly, so no case spawns git
lint_files.git_run.run_git = _no_git


def lint_tree(files: dict[str, str], surface: str = "web-app") -> dict:
    """Contract rows by id, through the CLI, so its file selection is under test."""
    t = Path(throwaway_dir("dl-rendered-"))
    try:
        for name, text in {**files, "spec.md": "", "dark.md": ""}.items():
            (t / name).parent.mkdir(parents=True, exist_ok=True)
            (t / name).write_text(text, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            dl.main(["contracts", str(t), "--surface", surface,
                     "--spec", str(t / "spec.md"), "--spec-dark", str(t / "dark.md")])
        return {c["id"]: c for c in json.loads(out.getvalue())}
    finally:
        shutil.rmtree(t, ignore_errors=True)


# ---- unserved pages ----

unserved = lint_tree({"app/static/index.html": "<span>Home</span>",
                      "docs/design/study.html": PAGE,
                      "docs/run/report.js": "el.textContent = '→';",
                      "tests/fixtures/page.html": PAGE})
check(unserved["glyph-icons"]["status"] == "PASS", "glyphs under docs/ and tests/ add no finding")
check(unserved["icon-set"]["status"] == "NA", "emoji under docs/ and tests/ add no finding")

served = lint_tree({"app/static/docs/help.html": PAGE})
check(served["glyph-icons"]["status"] == "WARN", "a nested static/docs/ page is served, so still read")

# ---- console arguments ----

LOG = "console.warn(`⚠️ retry (${n}) → ${path(\")\")}`, e);\n"
logged = lint_tree({"app.js": LOG,
                    "index.html": f"<script>\n{LOG}</script>"})
check(logged["icon-set"]["status"] == "NA", "an emoji inside a console.warn call adds no finding")
check(logged["glyph-icons"]["status"] == "PASS", "an arrow inside a console.warn call adds no finding")

after = lint_tree({"app.js": LOG + "el.textContent = '→';\n"})
check(after["glyph-icons"]["detail"].endswith("app.js:2"),
      "text after a console call is still read, on its own line")

# ---- modal-header: only a footer Cancel counts ----

HEAD = ('<dialog id="d"><h2>Sources</h2><button class="close" aria-label="Close"></button>'
        '<div class="body"><input name="q">')
INLINE = (HEAD + '<div class="row settings-actions"><button type="button">Cancel</button></div>'
          '<div class="row settings-actions"><button type="button">Add</button></div></div>'
          '<div class="detail-actions"><button type="submit">Save</button></div></dialog>')
check(run_contracts(GOOD_CSS, INLINE)["modal-header"]["status"] == "PASS",
      "an inline body Cancel beside a header close passes")

for tag, attrs in (("div", ' class="detail-actions"'), ("footer", "")):
    bad = HEAD + f"</div><{tag}{attrs}><div><button>Cancel</button></div><button>Save</button></{tag}></dialog>"
    check(run_contracts(GOOD_CSS, bad)["modal-header"]["status"] == "FAIL",
          f"a Cancel in the closing <{tag}> still fails, nested one level")

# ---- accepted entries across two files ----

ROW = "bad header: a.html:{} footer Cancel; b/c.html:{} footer Cancel"
_acc = Path(throwaway_dir("dl-accline-"))
try:
    (_acc / ".fleet.toml").write_text(
        '[[design.accepted]]\ncheck = "modal-header"\ntarget = "a.html"\n'
        f'detail = "{ROW.format(4, 8)}"\nreason = "inline"\n', encoding="utf-8")
    for lines in ((9, 8), (4, 30)):
        finding = {"id": "modal-header", "status": "FAIL", "detail": ROW.format(*lines),
                   "evidence": f"a.html:{lines[0]}"}
        rows = apply_accepted(_acc, [finding])
        check([r["status"] for r in rows] == ["ACCEPTED"],
              f"an entry spanning two files still matches at lines {lines}")
finally:
    shutil.rmtree(_acc, ignore_errors=True)

# ---- a web page published from docs/ ----

site = lint_tree({"docs/index.html": "<h1>Site</h1>"}, surface="web-page")
check(any(c["status"] != "NA" for c in site.values()),
      "a web page whose docs/index.html is the site is still read")

_h.report_and_exit("test_rendered_only")
