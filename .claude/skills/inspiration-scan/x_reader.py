"""Read-only X timeline reader for /inspiration-scan, driven through a real Chrome.

Runs under a Python that has Playwright (app-launcher's `.venv`), spawned by
`scan.py`, because fleet-config's own runtime is stdlib-only. It only opens
profile pages and reads what renders: it never posts, likes, follows or clicks
anything. The X API is paid, so this reads the logged-in web UI instead.

  read   stdin: {"handles": [...], "profile_dir": "...", "since": ISO, "scrolls": N}
         stdout: {"sources": [{"handle", "status", "reason", "items": [...]}]}
  check  --profile-dir DIR   stdout: {"login": "yes|no|unknown", "detail": "..."}
  login  --profile-dir DIR   opens the dedicated profile headed at the X login
         page, waits until the window is closed (one-time owner step), then
         reopens the profile to confirm the login took.

A login wall or a challenge page stops the pass: every handle not yet read is
reported `not-read` with that reason, so an expired session is never mistaken
for a quiet day.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

# The Playwright Python this runs under has neither this folder nor fleet-config's
# shared package on its path, and `x_session` imports `fleet_core`.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skills" / "_lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import x_session  # noqa: E402

X_HOME = "https://x.com"
# The reason scan.py maps to its own login-needed state.
REASON_LOGGED_OUT = "logged-out"
# Long enough for a profile page to render its first posts on a slow night.
RENDER_TIMEOUT_MS = 15000
# A pause between accounts in the range a person clicking through would take.
PACE_RANGE_S = (4.0, 9.0)
SCROLL_PAUSE_S = 2.0
# X serves profile pages, posts included, to logged-out visitors without
# redirecting, so the URL alone cannot tell. The account menu renders only for a
# signed-in session, the login link only for a signed-out one. A page showing
# neither while the auth cookie is held is unrecognised, never "logged out".
SIGNED_IN_SELECTOR = 'button[aria-label="Account menu"]'
SIGNED_OUT_SELECTOR = 'a[href*="mode=login"], a[href*="/i/flow/login"]'
AUTH_COOKIE = "auth_token"
LOGIN_URL_MARKERS = ("/login", "/i/flow/", "/i/jf/onboarding")
LOGIN_YES, LOGIN_NO, LOGIN_UNKNOWN = "yes", "no", "unknown"
REASON_UNRECOGNISED = "page-not-recognised"
# The picture of an unrecognised page, kept beside the profile: it shows the signed-in
# account, so it stays machine-local, and each one overwrites the last.
SCREENSHOT_NAME = "x-unrecognised.png"
# A status id carries its creation time: milliseconds since this epoch, above bit 22.
_ID_EPOCH_MS = 1288834974657

# A quoted post is an `article` nested in the post quoting it, so each field is
# taken from the outer post's own elements.
_EXTRACT_JS = """(handle) => {
  const out = [];
  const permalink = new RegExp('^/' + handle + '/status/[0-9]+$', 'i');
  for (const art of document.querySelectorAll('article')) {
    if (art.parentElement.closest('article')) continue;
    const own = (selector) => [...art.querySelectorAll(selector)].filter((el) => el.closest('article') === art);
    const anchor = own('a[href]').find((a) => permalink.test(a.getAttribute('href')));
    if (!anchor) continue;
    const body = own('div[dir="auto"][lang]')[0];
    out.push({href: anchor.getAttribute('href'), text: body ? body.innerText : ''});
  }
  return out;
}"""


def login_state(url: str, signed_in: bool, signed_out: bool, auth_cookie: bool) -> str:
    """`yes`, `no` or `unknown`: whether this page was served to a signed-in session."""
    if any(marker in url.lower() for marker in LOGIN_URL_MARKERS):
        return LOGIN_NO
    if signed_in:
        return LOGIN_YES
    return LOGIN_NO if signed_out or not auth_cookie else LOGIN_UNKNOWN


def classify_page(url: str, page_text: str, login: str) -> Optional[str]:
    """A reason the pass cannot read this page, or None when posts can be read."""
    lowered = url.lower()
    if "/account/access" in lowered or "captcha" in lowered or "arkose" in page_text.lower():
        return "challenge"
    return {LOGIN_NO: REASON_LOGGED_OUT, LOGIN_UNKNOWN: REASON_UNRECOGNISED}.get(login)


def _published(href: str) -> Optional[_dt.datetime]:
    """When the post behind a `/<handle>/status/<id>` link was made."""
    tail = href.split("?", 1)[0].rsplit("/", 1)[-1]
    if not tail.isdigit():
        return None
    return _dt.datetime.fromtimestamp(((int(tail) >> 22) + _ID_EPOCH_MS) / 1000, tz=_dt.timezone.utc)


def posts_from_raw(raw: List[Dict[str, Any]], since: _dt.datetime) -> List[Dict[str, Any]]:
    """Dedupe extracted posts and keep those at or after `since`."""
    seen, posts = set(), []
    for entry in raw:
        href = entry.get("href") or ""
        if not href or href in seen:
            continue
        seen.add(href)
        published = _published(href)
        if published is None or published < since:
            continue
        posts.append({"link": X_HOME + href.split("?", 1)[0], "text": str(entry.get("text", "")),
                      "published": published.isoformat()})
    return posts


def _wait_for(page: Any, selector: str, label: str) -> None:
    try:
        page.wait_for_selector(selector, timeout=RENDER_TIMEOUT_MS)
    except Exception as exc:  # Playwright's TimeoutError; the page state afterwards says why
        print(f"{label}: nothing matched within {RENDER_TIMEOUT_MS} ms ({type(exc).__name__})", file=sys.stderr)


def _open_page(page: Any, path: str) -> str:
    """Load an X page and say whether it was served signed in."""
    page.goto(f"{X_HOME}/{path}", wait_until="domcontentloaded")
    _wait_for(page, f"{SIGNED_IN_SELECTOR}, {SIGNED_OUT_SELECTOR}", path)
    return login_state(page.url, page.query_selector(SIGNED_IN_SELECTOR) is not None,
                       page.query_selector(SIGNED_OUT_SELECTOR) is not None,
                       any(c.get("name") == AUTH_COOKIE for c in page.context.cookies(X_HOME)))


def _screenshot(page: Any, profile_dir: Path) -> str:
    """Save what an unrecognised page looks like; the path, or "" when none could be saved."""
    target = profile_dir.parent / SCREENSHOT_NAME
    try:
        page.screenshot(path=str(target))
    except Exception as exc:  # a failed picture must not end the pass it is only describing
        print(f"screenshot failed ({type(exc).__name__})", file=sys.stderr)
        return ""
    return str(target)


def _read_handle(page: Any, handle: str, since: _dt.datetime, scrolls: int,
                 profile_dir: Path) -> Dict[str, Any]:
    login = _open_page(page, handle)
    if login == LOGIN_YES:
        _wait_for(page, "article", handle)
    blocked = classify_page(page.url, page.inner_text("body"), login)
    if blocked:
        status = "unknown" if blocked == REASON_UNRECOGNISED else "not-read"
        result = {"handle": handle, "status": status, "reason": blocked, "items": []}
        if blocked == REASON_UNRECOGNISED:
            result["screenshot"] = _screenshot(page, profile_dir)
        return result
    raw: List[Dict[str, Any]] = []
    for _ in range(scrolls):
        raw.extend(page.evaluate(_EXTRACT_JS, handle))
        page.mouse.wheel(0, 2400)
        time.sleep(SCROLL_PAUSE_S)
    raw.extend(page.evaluate(_EXTRACT_JS, handle))
    if not raw:
        return {"handle": handle, "status": "not-read", "reason": "no posts rendered", "items": []}
    return {"handle": handle, "status": "ok", "reason": "", "items": posts_from_raw(raw, since)}


def read_all(request: Dict[str, Any]) -> Dict[str, Any]:
    from playwright.sync_api import sync_playwright

    handles = [str(h) for h in request.get("handles", [])]
    since = _dt.datetime.fromisoformat(str(request["since"]))
    scrolls = int(request.get("scrolls", 3))
    profile_dir = Path(request["profile_dir"])
    results: List[Dict[str, Any]] = []
    with sync_playwright() as pw:
        context = x_session.open_context(pw, profile_dir)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            for index, handle in enumerate(handles):
                result = _read_handle(page, handle, since, scrolls, profile_dir)
                results.append(result)
                if result["reason"] in {REASON_LOGGED_OUT, "challenge"}:
                    results.extend({"handle": h, "status": "not-read", "reason": result["reason"], "items": []}
                                   for h in handles[index + 1:])
                    break
                time.sleep(random.uniform(*PACE_RANGE_S))  # noqa: S311 - pacing jitter, not security
        finally:
            context.close()
    return {"sources": results}


def check(profile_dir: Path) -> Dict[str, str]:
    """Open the profile as a read does and report whether X serves it signed in."""
    from playwright.sync_api import sync_playwright

    try:
        with sync_playwright() as pw:
            context = x_session.open_context(pw, profile_dir)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                state = _open_page(page, "home")
                blocked = classify_page(page.url, page.inner_text("body"), state)
            finally:
                context.close()
    except Exception as exc:  # a browser that cannot run proves nothing about the login
        return {"login": LOGIN_UNKNOWN, "detail": f"{type(exc).__name__}: {exc}"[:300]}
    return {"login": LOGIN_UNKNOWN if blocked == "challenge" else state, "detail": blocked or ""}


def login(profile_dir: Path) -> int:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        context = x_session.open_context(pw, profile_dir)
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(f"{X_HOME}/login")
        print("Log into X in the Chrome window, then close the window.", flush=True)
        context.wait_for_event("close", timeout=0)
    print("Checking the login; the profile opens once more for a few seconds.", flush=True)
    result = check(profile_dir)
    if result["login"] == LOGIN_YES:
        print("Profile saved: X is signed in.", flush=True)
        return 0
    if result["login"] == LOGIN_NO:
        print("The login did not take: X still reads signed out. Run login-x again.", flush=True)
    else:
        print(f"Could not confirm the login ({result['detail'] or 'page not recognised'}).", flush=True)
    return 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only X timeline reader for /inspiration-scan.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("read", help="read handles named on stdin as JSON")
    login_parser = sub.add_parser("login", help="log into X once in the dedicated profile")
    login_parser.add_argument("--profile-dir", required=True)
    check_parser = sub.add_parser("check", help="report whether the dedicated profile is signed in")
    check_parser.add_argument("--profile-dir", required=True)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "login":
        return login(Path(args.profile_dir))
    if args.command == "check":
        print(json.dumps(check(Path(args.profile_dir))))
        return 0
    try:
        result = read_all(json.loads(sys.stdin.read() or "{}"))
    except x_session.ProfileLocked as exc:
        result = {"error": "profile-locked", "detail": str(exc)}
    except Exception as exc:  # any browser failure reaches scan.py as one named state
        result = {"error": "browser-failed", "detail": f"{type(exc).__name__}: {exc}"[:300]}
    print(json.dumps(result))
    return 0 if "error" not in result else 1


if __name__ == "__main__":
    sys.exit(main())
