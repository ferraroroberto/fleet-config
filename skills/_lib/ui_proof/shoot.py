"""The Playwright child of `ui_proof capture`: one state of one URL at named viewports x themes.

`capture_run.py` spawns this file by path with the target repo's own `.venv` interpreter, because
Playwright lives in the fleet apps' venvs and this repo's venv stays stdlib-only. It loads the URL
(a loopback instance of the app), optionally clicks the given selectors to reach the state (taps
on a phone-width leg, which opens with touch), moves the pointer off the page, and
writes `<out>/<viewport>-<theme>.png` for each leg plus `<out>/shots.json`.

    <target-venv-python> shoot.py --url URL --out DIR --viewport phone=390x844 --viewport desktop=1280x900
        --theme light --theme dark [--click SELECTOR]... [--wait-ms N] [--theme-storage-key KEY]

Exit 0 when every leg was written, 1 when a leg failed (recorded in `shots.json`), 3 when the
browser could not start.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fleet_core import runtime_files  # noqa: E402

SETTLE_MS = 2000
CLICK_SETTLE_MS = 800
TIMEOUT_MS = 15000
# Narrower than any tablet: such a leg opens as a phone (touch, mobile layout, taps), so no
# mouse-only styling or bars show up in a "phone" screenshot.
PHONE_BELOW_PX = 600
# Outside the viewport, so nothing stays hovered; (0, 0) would hover whatever sits in the corner.
OFF_PAGE = (-1, -1)
HOVER_SETTLE_MS = 300  # long enough for a hover transition to fade out


def _size(text: str) -> Dict[str, int]:
    width, _, height = text.partition("x")
    return {"width": int(width), "height": int(height)}


def _leg(browser, args: argparse.Namespace, label: str, size: Dict[str, int], theme: str) -> Dict[str, object]:
    """Load the URL in a fresh context for one viewport x theme, reach the state, screenshot it.

    A leg owns its context because the colour scheme and the pre-paint theme seed are context-level and must not
    leak between legs. The loop is the explicit viewport x theme list the caller passes, walked one leg at a time.
    """
    png = Path(args.out) / f"{label}-{theme}.png"
    phone = size["width"] < PHONE_BELOW_PX
    # security-exempt: the repo's own app on this PC, whose certificate names the tailnet host
    ctx = browser.new_context(viewport=size, color_scheme=theme, ignore_https_errors=True,
                              has_touch=phone, is_mobile=phone)
    try:
        if args.theme_storage_key:
            ctx.add_init_script(f"try{{localStorage.setItem({json.dumps(args.theme_storage_key)},{json.dumps(theme)})}}catch(e){{}}")
        page = ctx.new_page()
        page.set_default_timeout(TIMEOUT_MS)
        page.goto(args.url, wait_until="domcontentloaded")
        page.evaluate("t => { document.documentElement.dataset.theme = t; }", theme)
        page.wait_for_timeout(args.wait_ms)
        for selector in args.click:
            (page.tap if phone else page.click)(selector)
            page.wait_for_timeout(CLICK_SETTLE_MS)
        page.mouse.move(*OFF_PAGE)
        page.wait_for_timeout(HOVER_SETTLE_MS)
        page.screenshot(path=str(png))
    finally:
        ctx.close()
    return {"viewport": label, "theme": theme, "screenshot": str(png)}


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--viewport", action="append", required=True, help="'<label>=<W>x<H>'")
    ap.add_argument("--theme", action="append", required=True)
    ap.add_argument("--click", action="append", default=[])
    ap.add_argument("--wait-ms", type=int, default=SETTLE_MS)
    ap.add_argument("--theme-storage-key", default="")
    args = ap.parse_args(argv)
    from playwright.sync_api import sync_playwright

    shots: List[Dict[str, object]] = []
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001 — a missing engine is its own exit code, not a crash
            print(f"BROWSER_FAILED: {str(exc)[:300]}", file=sys.stderr)
            return 3
        try:
            for spec in args.viewport:
                label, _, dims = spec.partition("=")
                for theme in args.theme:
                    try:
                        shots.append(_leg(browser, args, label, _size(dims), theme))
                    except Exception as exc:  # noqa: BLE001 — one failed leg is reported, the rest still run
                        shots.append({"viewport": label, "theme": theme, "error": str(exc)[:300]})
        finally:
            browser.close()
    runtime_files.save_text(Path(args.out) / "shots.json", json.dumps(shots), encoding="utf-8")
    return 1 if any("error" in s for s in shots) else 0


if __name__ == "__main__":
    sys.exit(main())
