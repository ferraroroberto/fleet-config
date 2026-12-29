"""Unit tests for design_lint's `palette-role` contract, the exemption marker and the opt-in rows.

Run: `.venv/Scripts/python.exe tests/unit/design_lint/test_design_lint_palette.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

from _suite import REPO, _h, check  # noqa: E402

# isort: split
import design_lint as dl  # noqa: E402
from design_lint.exemptions import exemptions  # noqa: E402
from design_lint.opt_in import mark_opt_in  # noqa: E402
from throwaway_dir import remove_dir, throwaway_dir  # noqa: E402

LIGHT = {"colors.accent": "#0969da", "colors.accent-p3": "oklch(0.52 0.18 256)", "colors.danger": "#cf222e",
         "components.nav-glass.tabbarBg": "rgba(255,255,255,0.62)"}
DARK = {"colors.accent": "#2f81f7", "colors.danger": "#f85149", "components.nav-glass.tabbarBg": "rgba(42,45,52,0.55)"}
DARK_BLOCK = ':root[data-theme="dark"] {{ {} }}'
MARK = "palette-role-exempt:"


def rows(**files: str) -> list[dict]:
    """The palette-role rows for stylesheets given by stem (`__` is a folder)."""
    root = Path(throwaway_dir("dl-pal-"))
    try:
        paths = []
        for name, css in files.items():
            path = root / (name.replace("__", "/") + ".css")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(css, encoding="utf-8")
            paths.append(path)
        return [r for r in dl.contracts(root, paths, [], [], LIGHT, DARK) if r["id"] == "palette-role"]
    finally:
        remove_dir(root)


def verdict(css: str, want: str) -> None:
    got = rows(a=css)
    check(len(got) == 1 and got[0]["status"] == want, f"{want} for {css!r} -> {got}")


# a stray literal, whatever its notation or its scope
for value in ("#d97757", "rgb(217 119 87)", "rgba(0, 0, 0, 0.5)", "hsl(15 60% 60%)", "tomato", "217 119 87",
              "linear-gradient(var(--accent), #d97757)", "var(--nowhere, #d97757)", "1px solid #d97757", "#fff"):
    verdict(f":root {{ --x: {value}; }}", "WARN")
    verdict(f".card {{ --x: {value} }}", "WARN")

# a role, a chain ending at one, or a derivation from one, in both themes
for value in ("var(--danger)", "var(--y)", "color-mix(in srgb, var(--danger) 16%, transparent)", "var(--danger, #d97757)",
              "color-mix(in oklab, var(--y), black 10%)", "rgb(from var(--danger) r g b / 0.2)",
              "color-mix(in srgb, color-mix(in srgb, var(--danger) 50%, white) 20%, var(--accent))"):
    verdict(f":root {{ --y: var(--accent); --x: {value}; }} " + DARK_BLOCK.format(f"--x: {value};"), "PASS")

# a derivation that brings its own colour, or has no palette colour to derive from
for value in ("color-mix(in srgb, var(--danger) 1%, #d97757)", "color-mix(in srgb, #fff000 20%, var(--danger))",
              "color-mix(in srgb, var(--nowhere) 16%, transparent)", "rgb(from #d97757 r g b / 0.2)",
              "color-mix(in srgb, white, black)"):
    verdict(f":root {{ --x: {value}; }}", "WARN")

# what is not a palette colour
for value in ("8px", "none", "transparent", "0 1px 2px rgba(0, 0, 0, 0.2)", "inset 0 0 0 1px var(--accent), 0 8px 24px #000",
              "url(data:image/svg+xml;utf8,<svg fill='red'/>)", '"Snow; #fff"', "calc(var(--gap) * 2)"):
    verdict(f":root {{ --x: {value}; }}", "PASS")
verdict("a { color: #fff; }", "NA")

# a role's own property carries the spec's value for its theme, or the wide-gamut twin
verdict(":root { --accent: #0969DA; --tabbar-bg: rgba(255, 255, 255, 0.62); } "
        "@media (color-gamut: p3) { :root { --accent: oklch(0.520 0.18 256); } } " + DARK_BLOCK.format("--accent: #2f81f7;"),
        "PASS")
verdict(".viewer { --accent: #111111; }", "WARN")
verdict(DARK_BLOCK.format("--accent: #0969da;"), "WARN")

# off the palette only in the dark theme, by selector and by media query
for dark in (DARK_BLOCK.format("--x: #d97757;"),
             '@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --x: #d97757; } }'):
    got = rows(a=":root { --x: var(--danger); }\n" + dark)
    check([r["detail"].split(": ", 1)[1] for r in got] == ["--x: #d97757 (dark) at a.css:2"], f"dark only: {got}")

# the marker: on the line, on the line above, never by a trailing comment above, and never without a reason
verdict(f":root {{ --x: #d97757; /* {MARK} a brand mark */ }}", "PASS")
verdict(f":root {{\n  /* {MARK} a scrim over any page,\n     in both themes */\n  --x: #d97757;\n}}", "PASS")
verdict(f":root {{\n  --y: #111; /* {MARK} a terminal */\n  --x: #d97757;\n}}", "WARN")
verdict(f":root {{\n  /* {MARK} a terminal */\n  --y: #111;\n  --x: #d97757;\n}}", "WARN")
verdict(":root { --x: #d97757; /* other-palette-role-exempt: no */ }", "WARN")
got = rows(a=f":root {{ --x: #d97757; /* {MARK} */ }}")
check("--x: #d97757" in got[0]["detail"] and "without a reason at a.css:1" in got[0]["detail"], f"bare marker: {got}")
verdict(f":root {{ --x: var(--danger); /* {MARK} */ }}", "WARN")

# one row per file, each naming its own strays; vendored and third-party files are not judged
got = rows(a=":root { --x: #d97757; }", b=":root { --z: #123456; }", c=":root { --ok: var(--x); }",
           _vendored__nav=":root { --v: #abcdef; }", vendor__lib=":root { --l: #abcdef; }")
check([r["evidence"] for r in got] == ["a.css:1", "b.css:1"], f"a row per file: {got}")
check("(s)" not in got[0]["detail"] and "showing" not in got[0]["detail"], "the row states no total a swap could hide in")

# the marker reader serves the JS rules too: a string is not a comment
js = ("const a = '#fff'; // js-color-exempt: canvas ink\nconst b = '// js-color-exempt: no';\n"
      "// js-color-exempt: chart ink\n// drawn on a canvas\nconst c = 1;\n/* js-color-exempt: */\n")
found = exemptions(js, "js", "js-color")
check(sorted(found.reasons) == [1, 3, 5] and found.bare == {6}, f"JS markers: {found}")

# opt-in rows keep their verdict beside a status no older reader counts
checks = [{"id": "palette-role", "status": "WARN"}, {"id": "palette-role", "status": "PASS"}, {"id": "icon-set", "status": "FAIL"}]
check([(r["status"], r.get("raised_status")) for r in mark_opt_in(checks)]
      == [("OPT-IN", "WARN"), ("PASS", None), ("FAIL", None)], "only an opt-in finding changes status")

# through the command line, with the real spec
root = Path(throwaway_dir("dl-pal-cli-"))
try:
    (root / "a.css").write_text(":root { --x: #d97757; }", encoding="utf-8")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = dl.main(["contracts", str(root), "--spec", str(REPO / "design.md"), "--spec-dark", str(REPO / "design.dark.md")])
    row = next(r for r in json.loads(out.getvalue()) if r["id"] == "palette-role")
    check(code == 0 and (row["status"], row["raised_status"]) == ("OPT-IN", "WARN"), f"the CLI reports it opt-in: {row}")
finally:
    remove_dir(root)

_h.report_and_exit("test_design_lint_palette")
