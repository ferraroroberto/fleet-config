"""The `shadow-layer` contract: shadows only on floating layers, through tokens, never pure black."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "skills" / "_lib"))

from design_lint.contracts import build_ctx  # noqa: E402
from design_lint.contracts.shadows import _check_shadow_layer  # noqa: E402

TOKENS = ":root { --shadow: 0 8px 24px rgba(31,35,40,0.12); --segment-shadow: 0 1px 3px rgba(31,35,40,0.18); }\n"


def _rows(css: str) -> list:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "app.css").write_text(css, encoding="utf-8")
        return _check_shadow_layer(build_ctx(root, [root / "app.css"], [], [], {}))


def _status(css: str) -> str:
    return _rows(css)[0]["status"]


def test_findings() -> None:
    cases = {
        "a literal shadow": ".card { box-shadow: 0 2px 8px rgba(31,35,40,0.2); }",
        "a token on a plain card": TOKENS + ".card { box-shadow: var(--shadow); }",
        "a token on one selector of a list": TOKENS + ".row-menu, .card { box-shadow: var(--shadow); }",
        "a menu in a condition only": TOKENS + "body:has(.menu) .card { box-shadow: var(--shadow); }",
        "a token valued black with alpha": ":root { --shadow: 0 8px 24px rgba(0,0,0,0.4); }",
        "a token valued #000": ":root { --tabbar-shadow: 0 8px 24px #000; }",
        "a black fallback": ".row-menu { box-shadow: var(--shadow, 0 4px 8px rgb(0 0 0 / 30%)); }",
        "a text shadow": ".title { text-shadow: 0 1px 2px var(--line); }",
        "a drop-shadow": ".icon { filter: drop-shadow(0 0 3px var(--bg)); }",
        "an app's own blurred property": ":root { --lift: 0 2px 6px var(--line); } .menu { box-shadow: var(--lift); }",
        "an unresolved property": ".menu { box-shadow: var(--from-nowhere); }",
        "a blurred layer beside a ring": ".card { box-shadow: 0 0 0 1px var(--line), 0 2px 6px var(--line); }",
    }
    for name, css in cases.items():
        assert _status(css) == "WARN", name


def test_passes() -> None:
    cases = {
        "a menu using the token": TOKENS + ".row-menu { box-shadow: var(--shadow); }",
        "a popover and a tip": TOKENS + ".folder-pop, .pg-tip { box-shadow: var(--shadow); }",
        "a nested selector": TOKENS + ".segmented { button[aria-pressed=true] { box-shadow: var(--segment-shadow); } }",
        "a switch thumb": TOKENS + ".switch .slider::before { box-shadow: var(--segment-shadow); }",
        "a zero-blur ring": ".card { box-shadow: 0 0 0 2px var(--accent); }",
        "an inset boundary": ".field { box-shadow: inset 0 0 0 1px var(--control-border); }",
        "a ring from a property": ":root { --ring: 0 0 0 2px var(--accent); } .x { box-shadow: var(--ring); }",
        "rings composed with the token": TOKENS + ".menu { box-shadow: 0 0 0 1px var(--card), var(--shadow); }",
        "no shadow": ".card { box-shadow: none; }",
        "a tinted mix of black": ":root { --shadow: 0 1px 3px color-mix(in srgb, black 40%, var(--fg)); }",
        "a declared exception": "/* shadow-layer-exempt: the lightbox glyph floats on any photo */\n"
                                ".icon { filter: drop-shadow(0 0 3px var(--bg)); }",
    }
    for name, css in cases.items():
        assert _status(css) in ("PASS", "NA"), name


def test_one_row_per_file_names_every_stray() -> None:
    rows = _rows("/* shadow-layer-exempt: */\n.a { box-shadow: 0 1px 2px red; }\n.b { box-shadow: 0 1px 2px red; }")
    assert len(rows) == 1 and rows[0]["id"] == "shadow-layer"
    assert ".a {" in rows[0]["detail"] and ".b {" in rows[0]["detail"] and "without a reason" in rows[0]["detail"]


if __name__ == "__main__":
    for _name, _test in list(globals().items()):
        if _name.startswith("test_"):
            _test()
            print(f"PASS {_name}")
