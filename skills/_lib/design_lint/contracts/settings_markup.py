"""The `settings-markup` contract: an app that vendors `settings-group` builds its Settings with it.

The `vendored` lens proves the copy is byte-exact, not that the app uses it: an
app can link the stylesheet and still draw its own Settings screen. So this
reads the app's own HTML and JavaScript for the `settings-page` shell and the
`settings-group-label` headers, and names every group header built another way:

- a heading, or an element with an `overline` or `*-overline` class, directly
  above a `settings-group` or as the first thing inside one;
- an overline anywhere inside the `settings-page` dialog;
- a `settings-*overline` class, in markup or set from JavaScript.

A detail sheet is its own dialog, so a heading there is not a group header.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import List, Set, Tuple

from ..css import strip_comments
from ..files import find_component, is_third_party, read_text, rel
from ._ctx import _ContractsCtx, _result

RULE = "settings-markup"

_SHELL_RE = re.compile(r"(?<![\w.-])settings-page(?![\w-])")
_LABEL_RE = re.compile(r"(?<![\w.-])settings-group-label(?![\w-])")
_LOCAL_OVERLINE_RE = re.compile(r"(?<![\w-])settings-(?:[\w-]*-)?overline(?![\w-])")
_TAG_RE = re.compile(r"<(/?)([a-zA-Z][\w-]*)([^<>]*)>")
_CLASS_RE = re.compile(r"""\bclass=(["'])(.*?)\1""", re.S)
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_Tag = Tuple[int, str, Set[str]]  # offset, name, classes


def _is_overline(classes: Set[str]) -> bool:
    return any(cls == "overline" or cls.endswith("-overline") for cls in classes)


def _is_other_header(tag: _Tag) -> bool:
    _pos, name, classes = tag
    return "settings-group-label" not in classes and (name in _HEADINGS or _is_overline(classes))


def _header_lines(text: str) -> List[int]:
    """The lines where `text` builds a Settings group header without `settings-group-label`."""
    found: Set[int] = {m.start() for m in _LOCAL_OVERLINE_RE.finditer(text)}
    before: _Tag = (0, "", set())
    in_page = in_sheet = False
    for m in _TAG_RE.finditer(text):
        name = m.group(2).lower()
        if m.group(1):
            if name == "dialog":
                in_page = in_sheet = False
            continue
        cls = _CLASS_RE.search(m.group(3))
        tag: _Tag = (m.start(), name, set(cls.group(2).split()) if cls else set())
        if name == "dialog":
            in_page = "settings-page" in tag[2]
            in_sheet = not in_page
        if not in_sheet and "settings-group" in tag[2] and _is_other_header(before):
            found.add(before[0])
        if not in_sheet and "settings-group" in before[2] and _is_other_header(tag):
            found.add(tag[0])
        if in_page and _is_overline(tag[2]):
            found.add(tag[0])
        before = tag
    return sorted({text.count("\n", 0, pos) + 1 for pos in found})


def _own_markup(ctx: _ContractsCtx) -> List[Tuple[Path, str]]:
    return [(path, strip_comments(read_text(path), "html" if path.suffix == ".html" else "js"))
            for path in ctx.html_files + ctx.js_files
            if not is_third_party(path) and "_vendored" not in path.parts]


def _check_settings_markup(ctx: _ContractsCtx) -> List[dict]:
    if find_component(ctx.vendored_root, "settings-group") is None:
        return [_result(RULE, "NA", "settings-group is not vendored")]
    if not ctx.index_files:
        return [_result(RULE, "NA", "no index.html found")]
    files = _own_markup(ctx)
    missing = [f"no {what}" for what, pattern in (("settings-page shell", _SHELL_RE),
                                                  ("settings-group-label header", _LABEL_RE))
               if not any(pattern.search(text) for _path, text in files)]
    sites = [f"{rel(ctx.root, path)}:{line}" for path, text in files for line in _header_lines(text)]
    problems = []
    if missing:
        problems.append(f"settings-group is vendored but the app's markup has {' and '.join(missing)}")
    if sites:
        problems.append("group header is not a settings-group-label at " + ", ".join(sites))
    if problems:
        return [_result(RULE, "FAIL", "; ".join(problems), sites[0] if sites else None)]
    return [_result(RULE, "PASS", "Settings uses the settings-group page shell and labels")]
