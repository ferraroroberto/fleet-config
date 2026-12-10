"""HTML/JS document scanning shared by the contract checks.

Structural facts a regex over one blob cannot answer: how the bar is anchored
in the installed app, whether the app shell is the superseded standalone
scroller, the status-bar meta, whether `nav.tabs` is nested inside `main.app`, where
rendered-text emoji glyphs actually live, and which `<dialog>` elements are
editor modals. Each returns plain data so a contract check stays a thin,
readable rule over it.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

from .css import strip_comments
from .files import is_third_party, read_text, rel
from .rules import GLYPH_ICON_CLASS

_STANDALONE_MEDIA_RE = re.compile(r"@media[^{]*display-mode:\s*standalone[^{]*\{")


def _standalone_blocks(css: str):
    """Yield the body of every `(display-mode: standalone)` media block in
    comment-stripped CSS; nesting inside another @media is fine (the inner
    standalone block is matched directly)."""
    for m in _STANDALONE_MEDIA_RE.finditer(css):
        depth, i = 1, m.end()
        start = i
        while i < len(css) and depth:
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
            i += 1
        yield css[start:i]


def standalone_shell_present(css: str) -> bool:
    """True when a `(display-mode: standalone)` media block makes the app shell
    the scroller: position: fixed + 100lvh sizing + overflow-y: auto. That is
    the superseded nav architecture — the design.md nav contract keeps the
    window as the scroller — so finding it reports drift."""
    for block in _standalone_blocks(css):
        if (re.search(r"position:\s*fixed", block) and "100lvh" in block
                and re.search(r"overflow-y:\s*auto", block)):
            return True
    return False


def standalone_bar_anchor_present(css: str) -> bool:
    """True when a `(display-mode: standalone)` media block anchors the bar from
    the top with the large viewport unit: a `.tabs` rule with `100lvh` and
    `bottom: auto`. An installed iOS app grows its viewport after launch, so a
    bottom anchor rides that growth; 100lvh is the final height from frame one."""
    for block in _standalone_blocks(css):
        for rule in re.finditer(r"([^{}]*)\{([^{}]*)\}", block):
            if (".tabs" in rule.group(1) and "100lvh" in rule.group(2)
                    and re.search(r"bottom:\s*auto", rule.group(2))):
                return True
    return False


def status_bar_style(html: str) -> Optional[str]:
    """The `content` of the `apple-mobile-web-app-status-bar-style` meta in
    comment-stripped HTML, lowercased, or None when the tag is absent."""
    for tag in re.finditer(r"<meta\b[^>]*>", html, re.I):
        if re.search(r"name=[\"']apple-mobile-web-app-status-bar-style[\"']",
                     tag.group(0), re.I):
            c = re.search(r"content=[\"']([^\"']*)[\"']", tag.group(0), re.I)
            return c.group(1).strip().lower() if c else ""
    return None


_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input",
              "link", "meta", "param", "source", "track", "wbr"}
_TAG_STREAM_RE = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)([^>]*)>")
_TAG_CLASS_RE = re.compile(r"class=[\"']([^\"']*)[\"']", re.I)


def nav_nested_in_app(html_files: List[Path]) -> bool:
    """True when a `<nav class="tabs">` is a DOM descendant of `<main
    class="app">` — the _vendored/nav/README.md load-bearing rule is that
    they must be `<body>` siblings; an installed iOS PWA can capture a fixed
    nav inside a scroll container and anchor it there instead of the
    viewport."""
    for p in html_files:
        text = strip_comments(read_text(p), "html")
        stack: List[Tuple[str, set]] = []
        for m in _TAG_STREAM_RE.finditer(text):
            closing, tag, attrs = m.group(1), m.group(2).lower(), m.group(3)
            if closing:
                for i in range(len(stack) - 1, -1, -1):
                    if stack[i][0] == tag:
                        del stack[i:]
                        break
                continue
            cls_m = _TAG_CLASS_RE.search(attrs)
            classes = set(cls_m.group(1).split()) if cls_m else set()
            if tag == "nav" and "tabs" in classes:
                if any(t == "main" and "app" in c for t, c in stack):
                    return True
            self_closing = attrs.rstrip().endswith("/") or tag in _VOID_TAGS
            if not self_closing:
                stack.append((tag, classes))
    return False


_EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"   # mahjong/cards, symbols & pictographs, transport, supplemental, emoticons
    "\U0001F1E6-\U0001F1FF"   # regional indicators (flags)
    "⌀-⏿"           # misc technical (e.g. the branch glyph U+2387)
    "☀-➿"           # misc symbols + dingbats (e.g. U+2605 star, U+2600 sun)
    "⬀-⯿"           # misc symbols and arrows
    "]"
)
# Arrows and geometric shapes drawn as text in place of an icon (refresh as a
# literal arrow, a dropdown caret as a triangle). Disjoint
# from the emoji ranges above, so a site is never counted by both scans.
_GLYPH_ICON_RE = re.compile(f"[{GLYPH_ICON_CLASS}]")   # arrows, geometric shapes
_TAG_RE = re.compile(r"<[^>]*>")
_SCRIPT_RE = re.compile(r"(<script\b[^>]*>)(.*?)(</script>)", re.S | re.I)
_CONSOLE_CALL_RE = re.compile(r"\bconsole\s*\.\s*[A-Za-z]+\s*\(")


def _closing_paren(js: str, start: int) -> Optional[int]:
    """Index of the `)` closing a call whose arguments begin at `start`, string
    literals skipped; None when it cannot be told."""
    depth, quote, i = 1, "", start
    while i < len(js):
        c = js[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = ""
            elif c == "\n" and quote != "`":
                return None
        elif c in "'\"`":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    return None


def _blank_console_args(js: str) -> str:
    """`js` with every `console.*(...)` argument blanked, newlines kept so
    `file:line` stays exact. A call with no findable end is left as it is."""
    out = list(js)
    for m in _CONSOLE_CALL_RE.finditer(js):
        end = _closing_paren(js, m.end())
        for i in range(m.end(), end or m.end()):
            if out[i] != "\n":
                out[i] = " "
    return "".join(out)


def find_emoji_sites(root: Path, html_files: List[Path], js_files: List[Path]
                      ) -> List[str]:
    """`file:line` for emoji glyphs in rendered text — see `_rendered_text_sites`."""
    return _rendered_text_sites(root, html_files, js_files, _EMOJI_RE)


def find_glyph_icon_sites(root: Path, html_files: List[Path], js_files: List[Path]
                          ) -> List[str]:
    """`file:line` for arrow / geometric-shape characters in rendered text —
    text glyphs standing in for a Lucide icon. Same
    exclusions as the emoji scan."""
    return _rendered_text_sites(root, html_files, js_files, _GLYPH_ICON_RE)


def _rendered_text_sites(root: Path, html_files: List[Path], js_files: List[Path],
                         pattern: "re.Pattern[str]") -> List[str]:
    """`file:line` for `pattern` in rendered text — HTML text nodes (tags
    stripped so attribute values don't count) and JS source (string literals
    used as UI copy, e.g. an empty-state message baked into a .js file, are
    indistinguishable from other JS text at grep level, so the whole file is
    scanned).

    Three things are *not* rendered text and are excluded: JS regex
    literals, whose character classes match glyphs coming *in* off a terminal
    rather than drawing any (app-launcher's `/^[●⏺•◉○]$/` reply-block parser),
    the arguments of `console.*` calls, which only a developer sees,
    and third-party `vendor/` bundles, whose internal glyph tables aren't the
    adopting app's icon choice and can't be fixed there anyway (xterm.js's
    VT100 DEC Special Graphics map)."""
    sites: List[str] = []
    for p in html_files:
        if is_third_party(p):
            continue
        text = strip_comments(read_text(p), "html")
        text = _SCRIPT_RE.sub(
            lambda m: m.group(1) + _blank_console_args(m.group(2)) + m.group(3), text)
        text_nodes = _TAG_RE.sub(" ", text)
        for m in pattern.finditer(text_nodes):
            line = text_nodes.count("\n", 0, m.start()) + 1
            sites.append(f"{rel(root, p)}:{line}")
    for p in js_files:
        if is_third_party(p):
            continue
        text = _blank_console_args(
            strip_comments(read_text(p), "js", blank_regex_literals=True))
        for m in pattern.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            sites.append(f"{rel(root, p)}:{line}")
    return sites

# ------------------------------------------------------------ editor modal
#
# A native <dialog> containing real editable fields is an "editor modal" and
# held to design.md's `modal` component contract (root cause: `.stacked` was
# styled only inside
# `.settings-card`, so the same class fell back to unstyled inline labels
# inside <dialog> forms, and raw <fieldset> groups had no CSS at all).
# A <form> wrapper is NOT required: home-automation's
# three JS-managed editors carry bare input/select fields with a plain
# type="button" Save, and the old form-based classifier NA'd every modal-*
# check for them. What makes a dialog an editor is the fields, not the
# wrapper; a field-less alert/results dialog stays out of scope.


_DIALOG_RE = re.compile(r"<dialog\b([^>]*)>(.*?)</dialog>", re.S | re.I)
_LABEL_CLASS_RE = re.compile(r"<label\b[^>]*\bclass=[\"']([^\"']*)[\"']", re.I)
_FIELDSET_OPEN_RE = re.compile(r"<fieldset\b([^>]*)>", re.I)
_BUTTON_RE = re.compile(r"<button\b([^>]*)>(.*?)</button>", re.S | re.I)
_FOOTER_CONTAINER_RE = re.compile(r"<(div|footer)\b([^>]*)>(.*?)</\1>", re.S | re.I)
_FIELDSET_TAG_PAT = re.compile(r"^fieldset(?:[.:#\[]|$)", re.I)
# a persistence boundary: submit buttons or save/apply/confirm/done-named
# controls — what separates a *staged* editor from a live-control dialog.
_SAVE_AFFORDANCE_RE = re.compile(
    r'type=["\']submit["\']|(?:id|class)=["\'][^"\']*(?:save|submit|apply|confirm|done)[^"\']*["\']',
    re.I)


def _editor_modals(root: Path, html_files: List[Path]) -> List[dict]:
    """`<dialog>` blocks that contain a real input/select/textarea — i.e.
    detail/rename/settings editors, not a plain alert or results dialog.
    A `<form>` wrapper is optional."""
    modals: List[dict] = []
    for p in html_files:
        text = strip_comments(read_text(p), "html")
        for m in _DIALOG_RE.finditer(text):
            attrs, inner = m.group(1), m.group(2)
            if not re.search(r"<input\b|<select\b|<textarea\b", inner, re.I):
                continue
            cls_m = _TAG_CLASS_RE.search(attrs)
            classes = set(cls_m.group(1).split()) if cls_m else set()
            line = text.count("\n", 0, m.start()) + 1
            modals.append({"file": rel(root, p), "line": line, "classes": classes,
                           "inner": inner, "text": text, "inner_start": m.start(2)})
    return modals


_CONTROL_RE = re.compile(r"<(button|input|select|textarea|label)\b", re.I)


def _in_footer(inner: str, pos: int) -> bool:
    """True when `pos` sits inside a `<footer>` or actions/footer container with
    no control after it. A row of actions with more of the form below it is an
    inline body row, not the dialog's footer."""
    stack: List[Tuple[str, bool, int]] = []
    for m in _TAG_STREAM_RE.finditer(inner):
        closing, tag, attrs = m.group(1), m.group(2).lower(), m.group(3)
        if not closing:
            if tag not in _VOID_TAGS and not attrs.rstrip().endswith("/"):
                cls_m = _TAG_CLASS_RE.search(attrs)
                footer = tag == "footer" or bool(
                    cls_m and re.search(r"actions|footer", cls_m.group(1), re.I))
                stack.append((tag, footer, m.start()))
            continue
        for i in range(len(stack) - 1, -1, -1):
            if stack[i][0] == tag:
                _, footer, opened = stack[i]
                if (footer and opened < pos < m.start()
                        and not _CONTROL_RE.search(inner, m.end())):
                    return True
                del stack[i:]
                break
    return False


def _loc_in_modal(modal: dict, local_pos: int) -> str:
    abs_pos = modal["inner_start"] + local_pos
    line = modal["text"].count("\n", 0, abs_pos) + 1
    return f"{modal['file']}:{line}"
