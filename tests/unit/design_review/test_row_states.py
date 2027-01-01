"""COMP-24 and COMP-25: a list whose rows do not fill in grey under the pointer, and an open row not in the selected tint.

The pure half: what the row walk makes of two fills, and `evaluate` over hand-built readings. The browser half is
`tests/e2e/design_review_browser/row_state_rules.py`.

Run: `<root>/.venv/Scripts/python.exe tests/unit/design_review/test_row_states.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import struct
import zlib
from typing import Optional

from _suite import _h, check  # noqa: E402
from design_review import evaluate as ev
from design_review.tells import row_walk
from design_review_support import MISSING, rubric, src_specs
from design_review_support import doc as _doc

CARD = {"light": [255, 255, 255], "dark": [22, 27, 34]}
GREY = {"light": [234, 238, 242], "dark": [33, 38, 45]}   # state-hover
TINT = {"light": [216, 231, 249], "dark": [26, 43, 68]}   # accent at 16% over the card


def fill(*bands: list, marked: bool = False) -> dict:
    return {"bands": list(bands) * (3 if len(bands) == 1 else 1), "marked": marked}


for theme in ("light", "dark"):
    rest, grey, tint = fill(CARD[theme]), fill(GREY[theme]), fill(TINT[theme])
    part = fill(GREY[theme], GREY[theme], CARD[theme])
    for now, hover, opened in ((grey, "filled", "grey"), (tint, "tinted", "tinted"), (rest, "none", "na"), (part, "partial", "grey"),
                               (fill(CARD[theme], marked=True), "none", "unmarked"), (None, "unread", "na")):
        check(row_walk.judge_hover(rest, now)["state"] == hover, f"{theme}: hovered {now} is {hover}")
        check(row_walk.judge_open(rest, now)["state"] == opened, f"{theme}: opened {now} is {opened}")
check(row_walk.judge_hover(fill([255, 255, 255]), fill([253, 254, 255]))["state"] == "none", "a rounding step is no fill")
check(row_walk.judge_hover(None, fill([0, 0, 0]))["state"] == row_walk.judge_open(None, fill([0, 0, 0]))["state"] == "unread", "a row with no reading at rest is unread")


def png(rows: list, filters: list) -> bytes:
    """An RGB PNG of `rows` of pixels, each row packed with its own filter method."""
    raw, above = b"", bytes(3 * len(rows[0]))
    for row, method in zip(rows, filters):
        line = bytes(v for px in row for v in px)
        raw += bytes([method])
        for i, v in enumerate(line):
            a, b, c = (line[i - 3] if i >= 3 else 0), above[i], (above[i - 3] if i >= 3 else 0)
            p = a + b - c
            paeth = a if abs(p - a) <= abs(p - b) and abs(p - a) <= abs(p - c) else b if abs(p - b) <= abs(p - c) else c
            raw += bytes([(v - (0, a, b, (a + b) // 2, paeth)[method]) & 255])
        above = line
    chunks = ((b"IHDR", struct.pack(">IIBBBBB", len(rows[0]), len(rows), 8, 2, 0, 0, 0)), (b"IDAT", zlib.compress(raw)), (b"IEND", b""))
    return b"\x89PNG\r\n\x1a\n" + b"".join(struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d)) for k, d in chunks)


_noise = [[((x * 7 + y * 31) % 256, (x * y) % 256, (x * 13) % 256) for x in range(9)] for y in range(5)]
check(row_walk.png_rows(png(_noise, [0, 1, 2, 3, 4])) == (3, [bytes(v for px in row for v in px) for row in _noise]), "a screenshot decodes under every PNG filter")
_row = [[(255, 255, 255)] * 30 + [(9, 9, 9)] * 40 + [(234, 238, 242)] * 30 for _ in range(10)]
_row[4] = [(200, 0, 0)] * 100   # a line of text across it
check(row_walk.bands(png(_row, [4] * 10)) == [[255, 255, 255], [9, 9, 9], [234, 238, 242]], "each band is its commonest colour, whatever is written over it")


def verdict(rule_id: str, rows: Optional[dict]) -> dict:
    d = _doc("compliant")
    d["screens"] = [s for s in d["screens"] if s["device"] == "desktop" and s["kind"] == "tab"][:1]
    d["screens"][0]["metrics"].pop("rows", None)
    if rows is not None:
        d["screens"][0]["metrics"]["rows"] = rows
    return next((r for r in ev.evaluate(d, rubric, src_specs)["rules"] if r["id"] == rule_id), MISSING)


def rows(*states: tuple, count: Optional[int] = None) -> dict:
    return {"count": len(states) if count is None else count,
            "lists": [{"sel": f"ul#l{i}", "row": "li", "hover": {"state": h, "why": h}, "open": {"state": o, "why": o}} for i, (h, o) in enumerate(states)]}


OK = ("filled", "tinted")
for rid, at, bad, clean in (("COMP-24", 0, ("none", "partial", "tinted"), "filled"), ("COMP-25", 1, ("grey", "unmarked"), "tinted")):
    def one(state: str, at: int = at) -> tuple:
        return (state, "tinted") if at == 0 else ("filled", state)
    for state in bad:
        got = verdict(rid, rows(OK, one(state), one("unread"), count=20))
        check(got["status"] == "fail" and got["evidence"][0]["items"] == [{"sel": "ul#l1 > li", "why": state}], f"{rid}: {state} fails whatever else is unknown -- {got['evidence']}")
    check(verdict(rid, rows(OK, one(clean)))["status"] == "pass", f"{rid}: {clean} passes")
    for reading, why in ((rows(OK, one("unread")), "ul#l1: unread"), (rows(OK, count=9), "9 lists"), ({"error": "boom"}, "boom"), (None, "before the rule existed")):
        got = verdict(rid, reading)
        check(got["status"] == "unmeasured" and why in got["reason"], f"{rid}: {why} is not confirmed -- {got['status']} {got['reason']}")
    check("no list of rows" in verdict(rid, rows())["reason"] and verdict(rid, rows())["status"] == "pass", f"{rid}: a tab with no list is n/a")
check("no row keeps an open state" in verdict("COMP-25", rows(("filled", "na")))["reason"], "COMP-25: rows that keep no open state are n/a")

_h.report_and_exit("test_row_states")
