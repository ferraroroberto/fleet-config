"""Unit tests for design_lint's `js-color-literal` contract.

Run: `.venv/Scripts/python.exe tests/unit/design_lint/test_design_lint_js_colors.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

from pathlib import Path

from _suite import _h, check  # noqa: E402

# isort: split
import design_lint as dl  # noqa: E402
from design_lint.opt_in import OPT_IN_CONTRACTS  # noqa: E402
from throwaway_dir import remove_dir, throwaway_dir  # noqa: E402

MARK = "js-color-literal-exempt:"


def rows(**files: str) -> list[dict]:
    """The js-color-literal rows for files given as `stem__suffix` (`___` is a folder)."""
    root = Path(throwaway_dir("dl-js-"))
    try:
        paths: dict[str, list[Path]] = {"js": [], "html": []}
        for name, text in files.items():
            stem, suffix = name.replace("___", "/").rsplit("__", 1)
            path = root / f"{stem}.{suffix}"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            paths[suffix].append(path)
        return [r for r in dl.contracts(root, [], paths["html"], paths["js"], {}, {})
                if r["id"] == "js-color-literal"]
    finally:
        remove_dir(root)


def named(text: str, *literals: str, kind: str = "js") -> None:
    """One WARN row naming exactly `literals`, in order."""
    got = rows(**{f"a__{kind}": text})
    found = [s.split(" at ")[0] for s in got[0]["detail"].split(": ", 1)[1].split("; ")] if got[0]["status"] == "WARN" else []
    check(found == list(literals), f"{literals} for {text!r} -> {got}")


def clean(text: str, kind: str = "js") -> None:
    got = rows(**{f"a__{kind}": text})
    check([r["status"] for r in got] == ["PASS"], f"PASS for {text!r} -> {got}")


# a hex in a chart option, an rgba() on a canvas, an inline style colour
named("new Chart(el, {data: {datasets: [{borderColor: '#d97757'}]}});", "#d97757")
named("ctx.fillStyle = 'rgba(217, 119, 87, 0.4)';", "rgba(217, 119, 87, 0.4)")
named('<div style="color: #d97757; margin: 0"></div>', "#d97757", kind="html")
named("<div style='background:rgb(1 2 3)'></div>", "rgb(1 2 3)", kind="html")

# a bare hex used as a colour: assignment, key, call, sibling token, list, CSS and SVG text
for source in ("el.style.background = '#fff';", "const c = { color: dark ? '#111' : '#fff' };",
               "ctx.strokeStyle = picked || '#fff';", "gradient.addColorStop(0, '#fff');",
               "el.style.setProperty('--x-bg', '#fff');", "const v = css('--card', '#fff');",
               "const t = { card: ['--card', '#fff'] };", "const colors = ['#111', '#fff'];",
               "const LIGHT_ANSI = Object.freeze({ x: '#fff' });", "const s = { 'fill': '#fff' };",
               "el.style.cssText = `border: 1px solid #fff`;", "el.innerHTML = '<p style=\"color:#fff\">';",
               "el.innerHTML = `<path fill=\"#fff\"/>`;", "el.style.background = 'linear-gradient(#fff, var(--x))';"):
    got = rows(a__js=source)
    check(got[0]["status"] == "WARN" and "#fff at a.js:1" in got[0]["detail"], f"colour use: {source!r} -> {got}")
for source in ("oklch(0.52 0.18 256)", "hsl(15, 60%, 60%)", "rgba(0,0,0,${alpha})"):
    named(f"const x = `{source.replace('${alpha}', '')}`;", source.replace("${alpha}", ""))

# a hex that is not a colour, a colour in a comment, a colour derived from a token
for source in ("document.querySelector('#add');", "const issue = '#3446';", "location.assign('/page#abc');",
               "const color = 1; // was '#fff'\n/* fill: '#fff' */", "ctx.fillText('#3446', 0, 0);",
               "const theme = { target: document.querySelector('#add') };", "el.style.background = 'url(#fade)';",
               "const color = `rgb(from var(--accent) r g b / 0.2)`;", "const color = `rgba(${r}, ${g}, ${b}, 1)`;",
               "if (/['\"]/.test(x)) { y = x.replace(/#fff/g, ''); }",
               "const accent = read('--accent'); const ref = '#3446';",
               "function paintColor() { return go('#add'); }", "const theme = () => { go('#add'); };"):
    clean(source)
clean('<a href="#add" data-x="#fff">#3446</a><!-- <p style="color:#fff"> -->', kind="html")

# an inline script is read as script, by the page's own line numbers
got = rows(a__html="<p>x</p>\n<script>\n  el.style.color = '#fff';\n</script>\n")
check("#fff at a.html:3" in got[0]["detail"], f"inline script: {got}")
clean('<script type="application/json">{"color": "#fff"}</script>', kind="html")

# one reasoned marker above a declaration covers the whole object; without a reason it is a finding
palette = "const ANSI = {\n  black: '#000',\n  red: '#c00',\n  nested: { blue: '#00c' },\n};\n"
clean(f"// {MARK} a program names these by number,\n// and the terminal takes literals\n" + palette)
clean(f"/* {MARK} token fallbacks */\nexport const TOKENS = {{\n  card: ['--card', '#fff'],\n}};\n")
named(f"// {MARK} the palette only\n" + palette + "el.style.color = '#fff';", "#fff")
got = rows(a__js=f"// {MARK}\n" + palette)
check("without a reason at a.js:1" in got[0]["detail"] and "#c00" in got[0]["detail"], f"bare marker: {got}")
named(f"// {MARK} the first only\nel.style.color = '#111';\nel.style.background = '#222';", "#222")
named(f"const A = {{ // {MARK} this line\n  color: '#111',\n}};", "#111")
named(f"// {MARK} not a declaration\nfunction paint() {{\n  el.style.color = '#111';\n}}", "#111")
clean(f'<!-- {MARK} a brand mark -->\n<div style="color:#fff"></div>', kind="html")
clean(f"<script>\n// {MARK} the picture's own white\nel.style.color = '#fff';\n</script>", kind="html")

# one row per file; a bundled library and a component copy are not judged
got = rows(a__js="el.style.color = '#111';", b__js="el.style.color = '#222';",
           vendor___lib__js="el.style.color = '#333';", _vendored___nav__js="el.style.color = '#444';")
check([r["evidence"] for r in got] == ["a.js:1", "b.js:1"], f"a row per file: {got}")
check([r["status"] for r in rows(vendor___lib__js="x.color = '#fff';")] == ["NA"], "a library alone is nothing to judge")
check("js-color-literal" in OPT_IN_CONTRACTS, "counts only where a repo switches it on")

_h.report_and_exit("test_design_lint_js_colors")
