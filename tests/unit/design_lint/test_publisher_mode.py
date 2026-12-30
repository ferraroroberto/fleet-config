"""Unit tests for `design_lint contracts --publisher DIR`, the mode of the repo that authors the shared components.

Run: `.venv/Scripts/python.exe tests/unit/design_lint/test_publisher_mode.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

from _suite import _h, check  # noqa: E402

# isort: split
import design_lint as dl  # noqa: E402
from throwaway_dir import remove_dir, throwaway_dir  # noqa: E402

DIR = "app/webapp/static/_vendored"
CHIP = f"{DIR}/controls/chip/chip.css"
CLEAN = ".chip { border-radius: var(--radius-pill); color: var(--ink); }\n"
SPEC = Path(__file__).resolve().parents[3]
STRAYS = {
    "shadow-layer": ".chip { box-shadow: 0 2px 8px rgba(0, 0, 0, 0.3); }",
    "tint-mix": ".chip { background: color-mix(in srgb, var(--accent) 12%, transparent); }",
    "radius-role": ".chip { border-radius: 8px; }",
    "hardcoded-color": ".chip { color: #d97757; }",
    "font-scale": ".chip { font-size: 13.5px; }",
    "accent-stripe": ".x { border-radius: var(--radius); border-left: 3px solid var(--accent); }",
}


def lint(files: dict[str, str], *args: str) -> tuple[int, dict[str, dict]]:
    """(exit code, contract rows by id) of the command line over a tree holding `files`."""
    root = Path(throwaway_dir("dl-pub-"))
    try:
        for name, body in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = dl.main(["contracts", str(root), "--spec", str(SPEC / "design.md"),
                            "--spec-dark", str(SPEC / "design.dark.md"), *args])
        rows = json.loads(out.getvalue())
        return code, {r["id"]: r for r in rows} if isinstance(rows, list) else rows
    finally:
        remove_dir(root)


def state(row: dict) -> str:
    return row.get("raised_status") or row["status"]


for rule, css in STRAYS.items():
    tree = {CHIP: CLEAN + css + "\n"}
    code, rows = lint(tree, "--publisher", DIR)
    check(code == 0 and state(rows[rule]) == "WARN", f"publisher: {rule} judges the component -> {rows[rule]}")
    code, rows = lint(tree)
    check(code == 0 and state(rows[rule]) in ("PASS", "NA"), f"app: {rule} skips the vendored copy -> {rows[rule]}")

code, rows = lint({CHIP: CLEAN}, "--publisher", DIR)
check(rows["published-components"]["detail"].startswith("judged 1 CSS, 0 HTML and 0 JS"),
      f"publisher: the first row counts what was read -> {rows['published-components']}")
check(all(state(rows[rule]) in ("PASS", "NA") for rule in STRAYS), "publisher: a clean component has no finding")
for rule in ("theme-toggle", "page-foot", "token-values", "desktop-measure", "vendored-class-override"):
    check(rows[rule]["status"] == "NA", f"publisher: {rule} needs an app -> {rows[rule]}")
check("published-components" not in lint({CHIP: CLEAN})[1], "app: no publisher row")

# only DIR is judged, and the gallery beside the components is not one
stray = STRAYS["radius-role"]
code, rows = lint({CHIP: CLEAN, f"{DIR}/demo/demo.css": stray, "app/site/static/_vendored/base/base.css": stray,
                   "app/styles/light.css": stray}, "--publisher", DIR)
check(state(rows["radius-role"]) == "PASS", f"publisher: other stylesheets are left out -> {rows['radius-role']}")

# nothing to judge is never a clean answer
for files in ({"app/app.css": CLEAN}, {f"{DIR}/demo/demo.css": CLEAN}):
    code, rows = lint(files, "--publisher", DIR)
    check(code == 3 and "no component stylesheet" in rows["error"], f"publisher: no component is exit 3 -> {code} {rows}")

# an exception written for an app-only check still matches its finding, so it does not read as stale
accepted = ('[[design.accepted]]\ncheck = "desktop-measure"\nreason = "a gallery"\n'
            'detail = "no desktop content cap found — spec: centered max-width 772px"\n')
code, rows = lint({CHIP: CLEAN, ".fleet.toml": accepted}, "--publisher", DIR)
check("accepted-exception" not in rows, f"publisher: the exception is not stale -> {rows.get('accepted-exception')}")

for args in (["vendored", ".", "--publisher", DIR], ["contracts", ".", "--surface", "web-page", "--publisher", DIR]):
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            dl.main(args)
        refused = False
    except SystemExit as exc:
        refused = exc.code == 2
    check(refused, f"publisher: refused with {args[0]} {args[2]}")

_h.report_and_exit("test_publisher_mode")
