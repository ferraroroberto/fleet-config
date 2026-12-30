"""The `js-color-literal` contract: a colour in JavaScript comes from a token.

A literal written in a script follows neither the theme nor the palette, and no
CSS contract reads it. This one reads the string literals of app-authored
scripts (inline `<script>` blocks included) and inline `style` attributes.

A colour function with a number as its first channel is a colour wherever it is
written. A bare hex is also an element id, an issue number or a URL fragment, so
it counts only where it is used as a colour: CSS or SVG text inside the string,
or a value whose key, variable, call or sibling token names a colour.

One row per file, naming every literal and stating no total, so a gate baseline
held to the row's words sees one literal swapped for another.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator, List, Tuple

from ..css import string_spans
from ..exemptions import Exemptions, blank_comments, exemptions
from ..files import read_text, rel
from ._ctx import _ContractsCtx, _file_row, _result

RULE = "js-color-literal"
_HEX = r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])"
_FUNC = r"(?<![\w-])(?:rgba?|hsla?|hwb|oklab|oklch|lab|lch)\(\s*[+-]?\.?\d[^)\"']*\)?"
_FUNC_RE = re.compile(_FUNC, re.I)
_ATTR_COLOUR_RE = re.compile(f"{_HEX}|{_FUNC}", re.I)
# The whole string is the colour, or it is a value only a colour sits in: a gradient or a border.
_BARE_RE = re.compile(rf"^\s*({_HEX})\s*(?:!important\s*)?$")
_VALUE_RE = re.compile(rf"(?:gradient\(|\b(?:solid|dashed|dotted|double)\b|\dpx\s).*?({_HEX})", re.S)
# CSS or SVG written inside a string: a colour property, a custom property, a paint attribute.
_DECL_RE = re.compile(
    r"(?<![\w-])(?:(?:[\w-]*color|background|border(?:-[\w-]+)?|outline|fill|stroke|(?:box|text)-shadow|--[\w-]+)"
    rf"\s*:[^;\"'<>{{}}]*?|(?:fill|stroke|color|stop-color|bgcolor)\s*=\s*\\?[\"']\s*)({_HEX})", re.I)
_COLOR_WORDS = frozenset("""color colors colour colours fill stroke bg fg background foreground palette swatch
swatches theme ansi accent tint shade gradient border outline shadow cursor black red green yellow blue magenta cyan
white grey gray orange purple pink""".split())
# A call takes a narrower list: `fillText` draws a string, whatever it holds.
_CALL_WORDS = frozenset({"color", "colour", "rgb", "rgba"})
_ATTR_CALLS = frozenset({"setProperty", "setAttribute"})
_SELECTOR_CALLS = frozenset({"querySelector", "querySelectorAll", "closest", "matches", "getElementById", "$", "$$"})
_WORD_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")

_SLOT = "\x00"
_SLOT_RE = re.compile(rf"{_SLOT}(\d+){_SLOT}")
# `name =`, `name:` or `'name':`, never a comparison or an arrow.
_BINDING_RE = re.compile(rf"([\w$]+|{_SLOT}\d+{_SLOT})\s*(?:(?:\|\||&&|\?\?|\+)?=(?![=>])|:)")
_CALLEE_RE = re.compile(r"([\w$]+)\s*$")
_BLOCK_OPENER_RE = re.compile(r"(?:\)|=>|\belse|\btry|\bfinally|\bdo|\bclass\s[\w$\s.]+)\s*$")
_DECLARATION_RE = re.compile(rf"\s*(?:export\s+)?(?:(?:const|let|var)\s|(?:[\w$.\[\]]+|{_SLOT}\d+{_SLOT})\s*[:=])")
_OPENERS, _CLOSERS = "([{", ")]}"

_SCRIPT_RE = re.compile(r"<script\b(?![^>]*\bsrc\s*=)(?![^>]*\btype\s*=\s*[\"'](?!module|text/javascript))[^>]*>"
                        r"(.*?)</script>", re.S | re.I)
_STYLE_ATTR_RE = re.compile(r"(?<![\w-])style\s*=\s*(\"[^\"]*\"|'[^']*')", re.I)
_URL_RE = re.compile(r"url\([^)]*\)")

_Site = Tuple[int, str]


def _blank_urls(text: str) -> str:
    """`url(#gradient)` names an element, not a colour."""
    return _URL_RE.sub(lambda m: " " * len(m.group(0)), text)


def _names_colour(name: str, words: frozenset = _COLOR_WORDS) -> bool:
    return name.startswith("--") or any(w.lower() in words for w in _WORD_RE.findall(name))


class _Script:
    """A script with comments blanked and each string literal swapped for a numbered slot."""

    def __init__(self, text: str) -> None:
        code = blank_comments(text, "js")
        self.strings: List[Tuple[int, str]] = []  # (offset of the content, content)
        self.slots: List[int] = []  # offset of each slot in `self.code`
        out: List[str] = []
        pos = size = 0
        for start, end in string_spans(text):
            before = code[pos:start]
            slot = f"{_SLOT}{len(self.strings)}{_SLOT}"
            out += [before, slot]
            self.slots.append(size + len(before))
            size += len(before) + len(slot)
            self.strings.append((start + 1, text[start + 1:end - 1]))
            pos = end
        self.code = "".join(out) + code[pos:]

    def _text_of(self, token: str) -> str:
        m = _SLOT_RE.fullmatch(token)
        return self.strings[int(m.group(1))][1] if m else token

    def _level(self, pos: int) -> Tuple[int, str, int]:
        """(index of the bracket enclosing `pos` or -1, the expression before `pos` at its
        depth, where the run of values beside `pos` starts)."""
        depth, i, kept, comma, semicolon = 0, pos - 1, [], -1, -1
        while i >= 0:
            c = self.code[i]
            if c in _CLOSERS:
                depth += 1
            elif c in _OPENERS:
                if not depth:
                    break
                depth -= 1
            elif not depth and c == ",":
                comma = max(comma, i)
            elif not depth and c == ";":
                semicolon = max(semicolon, i)
            if not depth and comma < 0 and semicolon < 0:
                kept.append(c)
            i -= 1
        # Commas part a call's arguments and a list's items, not an object's entries or two declarations.
        listed = i >= 0 and self.code[i] in "(["
        return i, "".join(reversed(kept)), max(i, semicolon if listed else max(comma, semicolon)) + 1

    def _has_token(self, start: int, end: int) -> bool:
        """True when a custom property name is written as a string in `code[start:end]`."""
        return any(self._text_of(m.group(0)).startswith("--") for m in _SLOT_RE.finditer(self.code, start, end))

    def used_as_colour(self, index: int) -> bool:
        """True when string `index` sits where its key, call, variable or sibling token names a colour."""
        pos, innermost = self.slots[index], True
        while True:
            opener, expression, beside = self._level(pos)
            if any(_names_colour(self._text_of(n)) for n in _BINDING_RE.findall(expression)):
                return True
            # `token('--x', '#fff')` and `['--x', '#fff']`: the literal is that token's fallback.
            if innermost and self._has_token(beside, pos):
                return True
            if opener < 0:
                return False
            bracket, head = self.code[opener], self.code[max(0, opener - 80):opener]
            if bracket == "{" and _BLOCK_OPENER_RE.search(head):
                return False
            if bracket == "(":
                m = _CALLEE_RE.search(head)
                callee = m.group(1) if m else ""
                if callee in _SELECTOR_CALLS:
                    return False
                if _names_colour(callee, _CALL_WORDS):
                    return True
                if innermost and callee in _ATTR_CALLS and any(
                        _names_colour(self._text_of(s.group(0)))
                        for s in _SLOT_RE.finditer(self.code, opener + 1, pos)):
                    return True
            pos, innermost = opener, False


def _script_sites(script: _Script, text: str, first_line: int) -> Iterator[_Site]:
    """(line, literal) for every colour written in a script's strings."""
    for index, (offset, content) in enumerate(script.strings):
        plain = _blank_urls(content)
        found = {m.start(): m.group(0) for m in _FUNC_RE.finditer(plain)}
        found.update({m.start(1): m.group(1) for m in _DECL_RE.finditer(plain)})
        value = _BARE_RE.match(plain) or _VALUE_RE.search(plain)
        if value and value.start(1) not in found and script.used_as_colour(index):
            found[value.start(1)] = value.group(1)
        for at, literal in sorted(found.items()):
            yield first_line + text.count("\n", 0, offset + at), literal


def _declaration_lines(code: str, line: int) -> range:
    """The lines of the object or array a declaration on `line` opens, or nothing."""
    lines = code.split("\n")
    if line > len(lines) or not _DECLARATION_RE.match(lines[line - 1]):
        return range(0)
    depth, opened = 0, False
    for number in range(line, len(lines) + 1):
        for c in lines[number - 1]:
            if c in _OPENERS:
                depth, opened = depth + 1, opened or (c != "(" and number == line)
            elif c in _CLOSERS:
                depth -= 1
        if not opened:
            break
        if depth <= 0:
            return range(line, number + 1)
    return range(0)


def _scan_script(text: str, first_line: int = 1) -> Tuple[List[_Site], Exemptions]:
    """A script's colour literals, and its markers by line of the whole file."""
    script = _Script(text)
    marks = exemptions(text, "js", RULE)
    for line, reason in marks.below.items():
        marks.reasons.update({n: reason for n in _declaration_lines(script.code, line)})
    shifted = Exemptions({n + first_line - 1: r for n, r in marks.reasons.items()},
                         {n + first_line - 1 for n in marks.bare})
    return list(_script_sites(script, text, first_line)), shifted


def _scan_page(text: str) -> Tuple[List[_Site], Exemptions]:
    """The colour literals of a page's inline scripts and `style` attributes, and its markers."""
    marks = exemptions(text, "html", RULE)
    markup = blank_comments(text, "html")
    sites: List[_Site] = []
    for m in _SCRIPT_RE.finditer(markup):
        inner_sites, inner = _scan_script(text[m.start(1):m.end(1)], markup.count("\n", 0, m.start(1)) + 1)
        sites += inner_sites
        marks.reasons.update(inner.reasons)
        marks.bare.update(inner.bare)
    tags = _SCRIPT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), markup)
    for attr in _STYLE_ATTR_RE.finditer(tags):
        for m in _ATTR_COLOUR_RE.finditer(_blank_urls(attr.group(1))):
            sites.append((tags.count("\n", 0, attr.start(1) + m.start()) + 1, m.group(0)))
    return sites, marks


def _file_sites(path: Path) -> Tuple[List[_Site], Exemptions]:
    """The undeclared colour literals of one script or page, and its markers."""
    text = read_text(path)
    sites, marks = _scan_page(text) if path.suffix.lower() == ".html" else _scan_script(text)
    return [s for s in sites if s[0] not in marks.reasons], marks


def _check_js_color_literal(ctx: _ContractsCtx) -> List[dict]:
    paths = ctx.own(ctx.js_files + ctx.html_files)
    if not paths:
        return [_result(RULE, "NA", "no script or page found")]
    rows = []
    for path in paths:
        where = rel(ctx.root, path)
        sites, marks = _file_sites(path)
        row = _file_row(RULE, "colour literals in script or inline style (design.md Colors)", where,
                        [(line, f"{literal[:40]} at {where}:{line}") for line, literal in sites], marks)
        rows += [row] if row else []
    return rows or [_result(RULE, "PASS", "every colour in script and inline style comes from a token, "
                                          "or is a declared exception")]
