"""Hover and open one row per list with a mouse, and read the fill of the whole row each time (COMP-24, COMP-25).

A screen measured at rest cannot show that a list has no hover, so this is a pass of its own in a fresh browser context
on each desktop leg. On every tab it finds the lists of rows that open or do something, moves the pointer over one row
of each and reads its fill at three places across it. On a synthetic run it then clicks that row, moves the pointer away
and reads the fill again. A live app's rows are hovered and never clicked: a row may open a session.

The fill is read from a screenshot of the row, never from computed styles: a layer hidden behind the row (swipe actions)
has a colour and is not seen. Whatever could not be read is `unread` with the reason, never a clean state.

    metrics.rows = {count, lists [{sel, row, hover: {state, why?}, open: {state, why?}}]} | {error}
        hover.state  filled | none | partial | tinted | unread
        open.state   tinted | grey | unmarked | na | unread
"""
from __future__ import annotations

import logging
import struct
import zlib
from collections import Counter
from typing import Callable, Dict, List, Optional, Tuple

log = logging.getLogger("design_review.walk")

LISTS_MAX = 8          # lists read per tab; `count` keeps the true total, so a tab past it is never a clean pass
PAINT_SETTLE_MS = 400  # a row's own colour transition, which design.md keeps under this
OPEN_SETTLE_MS = 1200
# The ordinary walk already waited out each tab's reads; a list still missing after this is reported, not waited for.
READS_MAX_MS, READS_STEP_MS = 3000, 100
BAND_INSET, BAND_W = 4, 20   # px: a band this wide, this far in, is mostly the row's own ground beside an avatar or a glyph
# A channel has to move this far to be a fill (blending rounds by 1 or 2; the hover grey moves one by 10 or more).
FILL_MIN = 4.0
# How much more saturated than the row at rest a fill is before it is a tint: the accent tint gains about 30, the hover grey under 9.
TINT_MIN = 16.0

_ROWS_JS = r"""
  const sel = (el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + [...el.classList].slice(0, 2).map(c => '.' + c).join('');
  const shown = (el) => { const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1 && getComputedStyle(el).visibility !== 'hidden' && (typeof el.checkVisibility !== 'function' || el.checkVisibility()); };
  const ROW = 'li, tr, button, a[href], label, details, [role=listitem], [role=row], [role=button], .action-row, .settings-row, .row-hover';
  const MAIN = 'button, a[href], label, summary, [role=button], [role=link]';
  const NOT_ROWS = 'nav, header, footer, .home-head, [role=navigation], [role=tablist], [role=menu], [role=menubar], [role=listbox], [role=radiogroup], [role=toolbar], [role=grid], [role=treegrid]';
  const OFF = ':disabled, [aria-disabled=true]';
  const SELECTED = '.is-open, .is-selected, [aria-selected=true], [aria-current]:not([aria-current=false])';
  // The one control a tap on the row lands on: the row itself, or a control over half its width and most of its height.
  const mainOf = (row) => { if (row.matches(MAIN)) return row.matches(OFF) ? null : row;
    const b = row.getBoundingClientRect();
    const inner = [...row.querySelectorAll(MAIN)].find(c => { const r = c.getBoundingClientRect(); return !c.matches(OFF) && shown(c) && r.width >= b.width * 0.5 && r.height >= b.height * 0.6; });
    return inner || (row.tabIndex >= 0 && getComputedStyle(row).cursor === 'pointer' ? row : null); };
  const words = (row) => (row.textContent || '').trim().slice(0, 40).replace(/\d+/g, '#');
  const collect = (exclude) => {
    const pane = document.querySelector('[role=tabpanel]:not([hidden])') || document.querySelector('section.pane:not([hidden])') || document.querySelector('main') || document.body;
    const groups = new Map();
    for (const el of pane.querySelectorAll(ROW)) {
      if (el.closest(NOT_ROWS) || el.closest('dialog, [role=dialog], [popover]') || (exclude && el.closest(exclude)) || !shown(el)) continue;
      const b = el.getBoundingClientRect(), p = el.parentElement.getBoundingClientRect();
      if (b.height < 32 || b.height > 200 || b.width < p.width * 0.8 || b.width < 160) continue;
      if (!groups.has(el.parentElement)) groups.set(el.parentElement, []);
      groups.get(el.parentElement).push(el); }
    const lists = [];
    groups.forEach((rows, list) => {
      // Rows of one list stack; a row that is inside another row's box is that row's own content.
      if (rows.length < 2 || rows[1].getBoundingClientRect().top < rows[0].getBoundingClientRect().bottom - 2) return;
      if (lists.some(l => l.rows.some(r => r.contains(list)))) return;
      const at = rows.findIndex(r => mainOf(r) && !r.matches(SELECTED) && !r.querySelector(SELECTED));
      if (at >= 0) lists.push({list, rows, at}); });
    return lists; };
  // The row under review; one the app drew again is found by its list, place and words.
  const find = (want, exclude) => {
    const kept = (window.__reviewRows || [])[want.i];
    if (kept && kept.isConnected) return kept;
    const again = collect(exclude).filter(l => sel(l.list) === want.sel).map(l => l.rows[want.at]);
    return again.find(row => row && words(row) === want.words) || null; };
"""

LISTS_JS = "(p) => {" + _ROWS_JS + r"""
  const lists = collect(p.exclude);
  window.__reviewRows = lists.map(l => l.rows[l.at]);
  return {mouse: matchMedia('(hover: hover) and (pointer: fine)').matches, lists: lists.map((l, i) => ({i, at: l.at, sel: sel(l.list), row: sel(l.rows[l.at]), words: words(l.rows[l.at])}))};
}"""

# The point to put the pointer on, and how the row opens. `covered` when something else is on top there.
AIM_JS = "(p) => {" + _ROWS_JS + r"""
  const row = find(p.want, p.exclude); if (!row) return null;
  row.scrollIntoView({block: 'center', behavior: 'instant'});
  const main = mainOf(row); if (!main) return null;
  const b = main.getBoundingClientRect(), x = b.left + b.width / 2, y = b.top + b.height / 2;
  const top = document.elementFromPoint(x, y), control = top && top.closest(MAIN + ', input, select, textarea');
  const away = main.matches('a[href]') && (main.target === '_blank' || main.hasAttribute('download') || main.origin !== location.origin);
  const noGo = p.noGo.some(s => { try { return !!main.closest(s); } catch (e) { return true; } });
  return {x, y, covered: !top || !row.contains(top), kind: control && control !== main && row.contains(control) ? 'control' : main.matches('summary, [aria-expanded]') ? 'disclosure' : main.matches('label') ? 'control' : away ? 'away' : noGo ? 'no_go' : 'opens'};
}"""

# Where the row is on the screen, and whether it is marked open; null when it is not shown, or something lies over it:
# a sheet's backdrop dims the row, which is no state of the row's.
BOX_JS = "(p) => {" + _ROWS_JS + r"""
  const row = find(p.want, p.exclude); if (!row || !shown(row)) return null;
  const b = row.getBoundingClientRect(), x = Math.max(0, b.left), y = Math.max(0, b.top);
  const width = Math.min(innerWidth, b.right) - x, height = Math.min(innerHeight, b.bottom) - y;
  const open = [0.05, 0.5, 0.95].every(at => { const top = document.elementFromPoint(x + width * at, y + height / 2); return top && row.contains(top); });
  return width < 80 || height < 8 || !open ? null : {clip: {x, y, width, height}, marked: row.matches(SELECTED) || !!row.querySelector(SELECTED)};
}"""


def png_rows(data: bytes) -> "Tuple[int, List[bytes]]":
    """`(bytes per pixel, rows)` of an 8-bit RGB or RGBA PNG, which is what a browser screenshot is."""
    at, packed, head = 8, b"", (0, 0, 0, 0, 0, 0, 0)
    while at < len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", data[at + 8:at + 21])
        elif kind == b"IDAT":
            packed += data[at + 8:at + 8 + size]
        at += size + 12
    width, height, depth, colour, _, _, interlaced = head
    if depth != 8 or colour not in (2, 6) or interlaced:
        raise ValueError("the screenshot is not an 8-bit RGB PNG")
    bpp = 3 if colour == 2 else 4
    step, rows, above = width * bpp, [], bytes(width * bpp)
    raw = zlib.decompressobj().decompress(packed, height * (step + 1))
    for y in range(height):
        start = y * (step + 1)
        method, line = raw[start], bytearray(raw[start + 1:start + 1 + step])
        for i in range(step if method else 0):
            left, up, corner = (line[i - bpp] if i >= bpp else 0), above[i], (above[i - bpp] if i >= bpp else 0)
            if method == 4:
                guess = left + up - corner
                near = min((abs(guess - left), 0, left), (abs(guess - up), 1, up), (abs(guess - corner), 2, corner))[2]
            else:
                near = {1: left, 2: up, 3: (left + up) // 2}[method]
            line[i] = (line[i] + near) & 255
        above = bytes(line)
        rows.append(above)
    return bpp, rows


def bands(data: bytes) -> List[List[int]]:
    """The commonest colour in a band at the row's left, middle and right."""
    bpp, rows = png_rows(data)
    width = len(rows[0]) // bpp
    return [list(Counter(row[x * bpp:x * bpp + 3] for row in rows for x in range(start, start + BAND_W)).most_common(1)[0][0])
            for start in (BAND_INSET, (width - BAND_W) // 2, width - BAND_INSET - BAND_W)]


def _moved(rest: List[float], now: List[float]) -> bool:
    return max(abs(now[i] - rest[i]) for i in range(3)) >= FILL_MIN


def _tint(rest: List[float], now: List[float]) -> bool:
    return (max(now) - min(now)) - (max(rest) - min(rest)) >= TINT_MIN


def _unread(why: str) -> Dict[str, object]:
    return {"state": "unread", "why": why}


def judge_hover(rest: Optional[dict], now: Optional[dict]) -> Dict[str, object]:
    """What the row does under the pointer, from its fill at rest and hovered."""
    if rest is None or now is None:
        return _unread("the row was covered or gone when its fill was read")
    pairs = list(zip(rest["bands"], now["bands"]))
    moved = [_moved(a, b) for a, b in pairs]
    if not any(moved):
        return {"state": "none", "why": "its fill does not change under the pointer"}
    if any(_tint(a, b) for a, b in pairs):
        return {"state": "tinted", "why": "hover is a colour tint, not the grey hover fill"}
    if not all(moved):
        return {"state": "partial", "why": "hover fills only part of the row"}
    return {"state": "filled"}


def judge_open(rest: Optional[dict], now: Optional[dict]) -> Dict[str, object]:
    """What the row shows once it has been opened and the pointer has left, from its fill at rest and now."""
    if rest is None:
        return _unread("the row was covered or gone when its fill was read")
    if now is None:
        return {"state": "na", "why": "opening it leaves or covers the list"}
    pairs = list(zip(rest["bands"], now["bands"]))
    if any(_tint(a, b) for a, b in pairs):
        return {"state": "tinted"}
    if any(_moved(a, b) for a, b in pairs):
        return {"state": "grey", "why": "the open row is grey, not the selected tint"}
    if now["marked"]:
        return {"state": "unmarked", "why": "the row is marked open and looks like the others"}
    return {"state": "na", "why": "the row keeps no open state"}


class _Rows:
    """One tab's lists, hovered and opened through `leg`."""

    def __init__(self, leg, tab: dict) -> None:
        self.leg, self.page, self.tab = leg, leg.page, tab
        self.params = {"exclude": ", ".join(leg.params.get("excludeSelectors") or []), "noGo": leg.no_go}

    def load(self, fresh: bool = True) -> dict:
        """The tab's lists, on a fresh page or the one the last tab left; `busy` while the page still waits for data."""
        if fresh:
            self.leg.open_base()
        if self.tab["index"] is not None:
            self.leg.open_tab(self.tab["index"])
        waited = 0
        while self.leg.inflight.pending and waited < READS_MAX_MS:
            self.page.wait_for_timeout(READS_STEP_MS)
            waited += READS_STEP_MS
        return {**self.page.evaluate(LISTS_JS, self.params), "busy": bool(self.leg.inflight.pending)}

    def _at(self, want: dict) -> dict:
        return {**self.params, "want": want}

    def _fill(self, want: dict) -> Optional[dict]:
        self.page.wait_for_timeout(PAINT_SETTLE_MS)
        box = self.page.evaluate(BOX_JS, self._at(want))
        return box and {"bands": bands(self.page.screenshot(clip=box["clip"])), "marked": box["marked"]}

    def _rest(self, want: dict) -> "tuple[Optional[dict], Optional[dict]]":
        """Where to aim, and the row's fill with the pointer in the page's corner."""
        aim = self.page.evaluate(AIM_JS, self._at(want))
        self.page.mouse.move(0, 0)
        return aim, self._fill(want)

    def hover(self, want: dict) -> Dict[str, object]:
        aim, rest = self._rest(want)
        if aim is None or aim["covered"]:
            return _unread("something else covers the row" if aim else "the row was gone before it was hovered")
        self.page.mouse.move(aim["x"], aim["y"])
        return judge_hover(rest, self._fill(want))

    def _still_there(self, want: dict) -> bool:
        """Whether the row opened before this one left it on the page and uncovered."""
        try:
            aim = self.page.evaluate(AIM_JS, self._at(want))
        except Exception as exc:  # noqa: BLE001 -- the last click left the page; a fresh load answers
            log.debug("row walk: the page changed under the last click: %s", _said(exc))
            return False
        return aim is not None and not aim["covered"]

    def open(self, want: dict) -> Dict[str, object]:
        """Click the row, on a fresh load of the tab when the last click took it away; only a synthetic run gets here."""
        if not self._still_there(want):
            want = next((l for l in self.load()["lists"] if (l["sel"], l["at"], l["words"]) == (want["sel"], want["at"], want["words"])), {})
            if not want:
                return _unread("the row was not there on a second load")
        aim, rest = self._rest(want)
        if aim is None or aim["covered"]:
            return _unread("something else covers the row" if aim else "the row was gone before it was opened")
        if aim["kind"] == "no_go":
            return _unread("the row sits inside a no_go selector")
        if aim["kind"] != "opens":
            return {"state": "na", "why": {"disclosure": "it unfolds in place", "control": "a tap on it is another control's", "away": "it leaves the app"}[aim["kind"]]}
        self.page.mouse.click(aim["x"], aim["y"])
        self.page.wait_for_timeout(OPEN_SETTLE_MS)
        self.page.mouse.move(0, 0)
        return judge_open(rest, self._fill(want))


def _said(exc: Exception) -> str:
    return (str(exc).splitlines() or [type(exc).__name__])[0][:120]


def _read_tab(leg, tab: dict, opens: bool, fresh: bool) -> Dict[str, object]:
    """One tab's reading. Hovering changes nothing, so only a tab after an opened row needs a `fresh` page."""
    rows = _Rows(leg, tab)
    seen = rows.load(fresh)
    if not seen["mouse"]:
        return {"error": "the page does not see a mouse on this leg, so no hover rule applies"}
    if seen["busy"] and not seen["lists"]:
        return {"error": "the tab was still reading its data and showed no list of rows"}
    lists: List[Dict[str, object]] = []
    for want in seen["lists"][:LISTS_MAX]:
        try:
            hover = rows.hover(want)
        except Exception as exc:  # noqa: BLE001 -- one row that cannot be read leaves the other lists to read
            hover = _unread(f"the row could not be hovered ({_said(exc)})")
        lists.append({"sel": want["sel"], "row": want["row"], "hover": hover,
                      "open": _unread("only a synthetic run opens a row")})
    for want, got in zip(seen["lists"], lists):
        if opens:
            try:
                got["open"] = rows.open(want)
            except Exception as exc:  # noqa: BLE001 -- a click that navigates away ends the page the row was on
                got["open"] = _unread(f"the row could not be opened ({_said(exc)})")
    return {"count": len(seen["lists"]), "lists": lists}


def walk(new_leg: Callable[[], tuple], screens: List[dict], opens: bool) -> None:
    """Read every tab's rows and leave them on its screen. `new_leg` gives a `(context, leg)` in a fresh context."""
    got: Dict[str, Dict[str, object]] = {}
    why = "the row pass did not show this tab"
    ctx, leg = new_leg()
    try:
        leg.open_base()
        leg.find_tabs()
        fresh = False
        for tab in list(leg.tabs):
            tab_id = str(tab["id"] or f"tab{tab['index']}")
            try:
                got[tab_id] = _read_tab(leg, tab, opens, fresh)
                fresh = opens and bool(got[tab_id].get("lists"))
            except Exception as exc:  # noqa: BLE001 -- one tab that does not open leaves the others to read
                fresh = True
                got[tab_id] = {"error": f"the row pass could not open this tab ({_said(exc)})"}
                log.warning("row walk %s: %s", tab_id, got[tab_id]["error"])
    except Exception as exc:  # noqa: BLE001 -- a pass that never loaded read no row
        why = f"the row pass did not load ({_said(exc)})"
        log.warning("row walk: %s", why)
    finally:
        ctx.close()
    for screen in screens:
        if screen.get("kind") == "tab" and isinstance(screen.get("metrics"), dict):
            screen["metrics"]["rows"] = got.get(str(screen.get("view"))) or {"error": why}
            log.info("rows %s: %s", screen.get("id"), screen["metrics"]["rows"])
