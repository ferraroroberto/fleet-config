"""Browser leg of the web-page design review: `measure_web` end to end against a fixture static site.

The fixture repo `tests/fixtures/design_review_web/site_repo/` has its own preview script
(`scripts/serve.py`), one page that meets every section 3 rule and three known-bad pages, one per
failure design.web.md section 3 names: `/squeeze` (the 152 px text column at 800 px, from a fixed
max track), `/menu` (a `backdrop-filter` header that collapses the fixed phone-menu panel), and
`/carousel` (fixed card widths leaving a partial card at 1440 px). Each bad page must fail its rule
and the good page must pass it, and the preview the review started must be gone afterwards.

Playwright comes from whichever sibling fleet checkout has it in its `.venv` (project-scaffolding,
then app-launcher); none is reported as a skip, never a pass. About a minute.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/e2e/design_review_web_browser/test_design_review_web_browser.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Tuple

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
sys.path.insert(0, str(REPO / "tests"))

from acceptance.shared import SKIP_EXIT  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from design_review.web import page_walk  # noqa: E402
from fleet_core.state_rows import pid_state  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

SITE_REPO = REPO / "tests" / "fixtures" / "design_review_web" / "site_repo"
FLEET = REPO.parent


def _metric(screens: Dict[str, dict], sid: str, path: str) -> object:
    node: object = (screens.get(sid) or {}).get("metrics") or {}
    for part in path.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return node


def walk_load_errors(doc: dict) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """Partition screen and cold-load errors into `(socket_buffer_errors, other_errors)`."""
    socket_errs: List[Tuple[str, str]] = []
    other_errs: List[Tuple[str, str]] = []
    for s in doc.get("screens") or []:
        sid = str(s.get("id"))
        if s.get("status") != "ok":
            reason = str(s.get("reason") or "")
            (socket_errs if page_walk.is_socket_buffer_error(reason) else other_errs).append((sid, reason))
            continue
        lcp = ((s.get("metrics") or {}).get("perf") or {}).get("lcp_ms")
        if isinstance(lcp, dict) and "error" in lcp:
            err = str(lcp["error"])
            (socket_errs if page_walk.is_socket_buffer_error(err) else other_errs).append((f"{sid}.perf", err))
    return socket_errs, other_errs


def _check_layout_and_seo(h: CheckHarness, screens: Dict[str, dict]) -> None:
    check = h.check

    def metric(sid: str, path: str) -> object:
        return _metric(screens, sid, path)

    # The 152px text column at 800px.
    squeezed = metric("tablet-light-squeeze", "page.text_column_squeezed") or []
    check(metric("tablet-light-squeeze", "page.text_column_squeezed_count") == 1 and "152px" in str(squeezed),
          f"/squeeze at 800px: the text column gets 152px of the row: {squeezed}")
    check(metric("tablet-light-home", "page.text_column_squeezed_count") == 0, "the home page's min() media role shares the row evenly")

    # The invisible menu panel: every link fails the hit test, though each has a box.
    misses = metric("phone-light-menu", "page.menu_hit_miss_count")
    check(misses == 5, f"/menu on a phone: all 5 links miss their own centre ({misses}: {metric('phone-light-menu', 'page.menu_hit_miss')})")
    check(any("backdrop-filter" in str(x) for x in metric("phone-light-menu", "page.header_contains_fixed") or []),
          "/menu: the header names its backdrop-filter")
    check(metric("phone-light-home", "page.menu_hit_miss_count") == 0, "the home page's phone menu passes the hit test")

    # A partial carousel card on a desktop.
    check(metric("desktop-light-carousel", "page.carousel_partial_card_count") == 1,
          f"/carousel at 1440px: the fixed-width cards leave a partial card ({metric('desktop-light-carousel', 'page.carousel_partial_card')})")
    check(metric("desktop-light-home", "page.carousel_partial_card_count") == 0, "the home page shows 3 whole cards at 1440px")
    check(metric("phone-light-home", "page.carousel_partial_card_count") == 0, "the home page shows 1 card plus the next card's edge on a phone")
    step = metric("desktop-light-home", "page.carousel_step_error_px")
    check(isinstance(step, (int, float)) and step <= 2, f"one arrow click moves one card plus the gap, arrows centred ({step})")

    # Search facts and the cold load, on the good page.
    for k in ("title_fail", "description_fail", "canonical_fail", "social_card_fail", "structured_data_fail", "redirect_fail",
              "robots_fail", "soft_404", "sitemap_mismatch"):
        check(metric("phone-light-home", f"seo.{k}") == [], f"home seo.{k} passes: {metric('phone-light-home', f'seo.{k}')}")
    lcp = metric("phone-light-home", "perf.lcp_ms")
    check(isinstance(lcp, (int, float)) and lcp > 0, f"a throttled cold load reports LCP ({lcp})")
    check(metric("phone-light-home", "perf.budget_over") == [], f"the home page is inside its budget: {metric('phone-light-home', 'perf.load')}")
    check(metric("desktop-light-home", "a11y.focus_ring_missing_count") == 0, "every focused element draws the browser's ring")


# What a stopped preview's process gets to finish ending: it is a child of the process the review stops.
PREVIEW_END_S = 15.0


def preview_ended(log: Path, seconds: float = PREVIEW_END_S) -> bool:
    """Did the process that served the preview end and let go of its log? Its port alone cannot say: another
    process can take it. Windows reports an exit before it closes the process's files, and an open log would keep
    the run folder from being removed, so the log is deleted here as the proof."""
    named = re.search(r"serving pid=(\d+)", log.read_text(encoding="utf-8", errors="replace")) if log.is_file() else None
    if named is None:
        return False
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if pid_state(int(named[1])) is False:
            try:
                log.unlink()
                return True
            except PermissionError:
                pass  # still open in the ending process
        time.sleep(0.1)
    return False


def check_walk_doc(h: CheckHarness, doc: dict, pages: List[str], device_count: int,
                   walk_contexts: object, preview_stopped: bool) -> None:
    """Assert the web-page review result; skip (not verified) only if `ERR_NO_BUFFER_SPACE` persisted alone."""
    check = h.check
    screens = {s["id"]: s for s in doc.get("screens") or []}
    check(doc.get("unmeasured") is None, f"the fixture site is measured: {doc.get('unmeasured')}")
    check((doc.get("preview") or {}).get("source") == "scripts/serve.py",
          f"the repo's own preview script is found: {doc.get('preview')}")
    check(preview_stopped, "the preview it started is stopped afterwards")

    socket_errs, other_errs = walk_load_errors(doc)
    if socket_errs and not other_errs:
        h.skip(f"web-page browser leg: OS socket error ({page_walk.SOCKET_BUFFER_ERROR}) persisted after retries -- NOT verified: {socket_errs}")
        return

    check(len(screens) == len(pages) * device_count and all(s["status"] == "ok" for s in screens.values()),
          f"{len(pages)} pages x {device_count} viewports measured: {[(k, s.get('reason')) for k, s in screens.items() if s['status'] != 'ok']}")
    check(walk_contexts == device_count,
          f"the walk reuses one context per viewport for all {len(pages)} pages, not one per page ({walk_contexts})")
    check(all(Path(str(s.get("screenshot"))).is_file() for s in screens.values()), "a full-page screenshot per page and viewport")
    _check_layout_and_seo(h, screens)


def main() -> None:
    os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(throwaway_dir("design-review-web-state-"))

    from design_review import capture, plan
    from design_review import rubric as rubric_mod
    from design_review.web import measure_web

    h = CheckHarness()
    interp = None
    for sibling in ("project-scaffolding", "app-launcher"):
        cand = capture.resolve_interpreter(plan.Target(name=sibling, root=FLEET / sibling, base_url="file:///"))
        if cand["status"] == "ok":
            interp = cand["python"]
            break

    if interp is None:
        h.skip("web-page browser leg: no sibling .venv with Playwright (project-scaffolding, app-launcher) -- NOT verified")
    else:
        rb = rubric_mod.load_rubric(measure_web.WEB_RUBRIC)
        tokens = measure_web.load_tokens(measure_web.WEB_SPEC)
        target = plan.Target(name="web-fixture", root=SITE_REPO, base_url="static-preview:pending")
        run_dir = throwaway_dir("design-review-web-run-")
        pages = ["/", "/squeeze", "/menu", "/carousel"]
        doc = measure_web.measure_web(target, rb, tokens, list(measure_web.DEVICES), run_dir, pages=pages, python_override=interp)
        raw_path = run_dir / "raw.json"
        walk_contexts = json.loads(raw_path.read_text(encoding="utf-8")).get("walk_contexts") if raw_path.is_file() else None
        preview_stopped = preview_ended(run_dir / "preview.log")
        check_walk_doc(h, doc, pages, len(measure_web.DEVICES), walk_contexts, preview_stopped)

    h.report_and_exit("test_design_review_web_browser", skip_code=SKIP_EXIT)


if __name__ == "__main__":
    main()
