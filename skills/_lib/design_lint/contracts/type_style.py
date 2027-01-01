"""`type-style`: every size, line height and weight an app types is a text style of the spec.

Read from stylesheets, inline `style` attributes and JavaScript. A `var()` chain is
followed to its ends, and a value that cannot be read (a property no stylesheet
defines, a size computed at run time) is a finding: it is not known to be on the
spec. Projected slides are left out only where the app's `.fleet.toml` says so:

    [design]
    slide_styles = ["app/static/slides.css", "app/static/deck/*.css"]
"""
from __future__ import annotations

import fnmatch
import itertools
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Tuple

from fleet_core import fleet_toml

from ..css import _ANY_DECL_RE, _BLOCK_RE, strip_comments
from ..exemptions import exemptions
from ..files import read_text, rel
from ..selectors import selector_group
from ..type_styles import CODE_ONLY, TAB_ONLY, TextStyle, length_px, spec_styles
from ._ctx import _ContractsCtx, _result

RULE = "type-style"
_PROPS = ("font", "font-size", "line-height", "font-weight")
_KEYWORDS = frozenset({"inherit", "initial", "unset", "revert", "revert-layer"})
_BOLD_PX = 22  # weight 700 starts at Title 2
_MAX_VALUES = 32  # a chain with more ends than this is reported as unreadable
_RATIO_SLACK = 0.001

_SCOPE_RE = {CODE_ONLY: re.compile(r"mono|\bcode\b|\bpre\b|\bkbd\b", re.I), TAB_ONLY: re.compile(r"tab", re.I)}
_CHIP_RE = re.compile(r"\bcode\b|\bkbd\b|code-inline|file-chip", re.I)
_ICON_RE = re.compile(r"icon|glyph|\bsvg\b|chevron", re.I)
_CONTROL_RE = re.compile(r"(?<![\w-])(?:input|select|textarea|button)(?![\w-])", re.I)
_ROOT_SEL_RE = re.compile(r"(?:html|:root)(?:\[[^\]]*\]|:[\w-]+(?:\([^)]*\))?)*", re.I)

_VAR_RE = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,((?:[^()]|\((?:[^()]|\([^()]*\))*\))*))?\)")
_DEFINE_RE = re.compile(r"(?<![\w-])(--[\w-]+)\s*:\s*([^;{}\"'<>]+)")
_SIZE_TOKEN_RE = re.compile(r"(?:\d*\.?\d+(?:px|rem|em|%|pt|vw|vh)|(?:x{1,3}-)?(?:small|large)|medium|smaller|larger|calc\(.*\)|clamp\(.*\))(?:/\S+)?")

_STYLE_ATTR_RE = re.compile(r"(?<![\w.-])style\s*=\s*\\?([\"'])(.*?)\\?\1", re.S)
_TAG_NAME_RE = re.compile(r"<([a-zA-Z][\w-]*)[^<>]*$")
_CLASS_ATTR_RE = re.compile(r"\bclass\s*=\s*\\?[\"']([^\"']*)")
_STYLE_BLOCK_RE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.S | re.I)
_SCRIPT_BLOCK_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.S | re.I)
_JS_PROPS = {"fontSize": "font-size", "lineHeight": "line-height", "fontWeight": "font-weight", "font": "font"}
_JS_SET_RES = (
    re.compile(r"\.style\.(fontSize|lineHeight|fontWeight|font)\s*=(?!=)\s*([^;\n]+)"),
    re.compile(r"\.style\[\s*[\"'](font-size|line-height|font-weight|font)[\"']\s*\]\s*=(?!=)\s*([^;\n]+)"),
    re.compile(r"setProperty\(\s*[\"'](font-size|line-height|font-weight|font)[\"']\s*,\s*([^;\n]+?)\)\s*(?:;|$)", re.M),
)
# A style object or a canvas font: only a literal that carries a CSS unit is a size.
_JS_LITERAL_RE = re.compile(r"(?:(?<![\w.-])(fontSize)\s*:|\.(font)\s*=(?!=))\s*([\"'`])([^\"'`\n]*\d(?:px|rem|em|%|pt)[^\"'`\n]*)\3")
_JS_CSSTEXT_RE = re.compile(r"(?:\.cssText\s*\+?=|setAttribute\(\s*[\"']style[\"']\s*,)\s*([\"'`])(.*?)\1", re.S)
_QUOTED_RE = re.compile(r"([\"'`])((?:(?!\1).)*)\1")


@dataclass
class _Decl:
    prop: str
    value: str
    line: int


@dataclass
class _Rule:
    """One declaration block: a CSS rule, a `style` attribute, or one JavaScript assignment."""

    selector: str
    decls: List[_Decl]
    where: str
    whole: bool = True  # False for one property set from JavaScript: what is beside it is unknown


@dataclass
class _Read:
    """What one rule sets, resolved; `size_line` is the line of the size that needs a line height."""

    sizes: List[float] = field(default_factory=list)
    size_line: Optional[int] = None
    under: bool = False  # an `em` size, which is under the bold floor
    weight_line: Optional[int] = None
    line_height: bool = False


def _line_at(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _clean(value: str) -> str:
    return re.sub(r"\s*!\s*important\s*$", "", value.strip(), flags=re.I).strip()


def _resolve(value: str, props: Dict[str, Set[str]], seen: Tuple[str, ...] = ()) -> Optional[List[str]]:
    """Every value `value` can end at, or None when a `var()` in it cannot be followed."""
    m = _VAR_RE.search(value)
    if not m:
        return None if "var(" in value or "${" in value else [value.strip()]
    name, fallback = m.group(1), m.group(2)
    if name in seen:
        return None
    candidates = sorted(props.get(name) or ([] if fallback is None else [fallback.strip()]))
    if not candidates:
        return None
    ends: List[str] = []
    heads: List[str] = []
    for candidate in candidates:
        resolved = _resolve(candidate, props, seen + (name,))
        if resolved is None:
            return None
        heads += resolved
    tails = _resolve(value[m.end():], props, seen)
    if tails is None:
        return None
    for head, tail in itertools.product(heads, tails):
        ends.append(f"{value[:m.start()]}{head} {tail}".strip() if tail else f"{value[:m.start()]}{head}".strip())
    return ends if len(ends) <= _MAX_VALUES else None


def _split_font(value: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """(weight, size, line height) of a `font` shorthand; size is None when it names none."""
    tokens = re.sub(r"\s*/\s*", "/", value).split()
    weight = None
    for token in tokens:
        if _SIZE_TOKEN_RE.fullmatch(token.lower()):
            size, _, line_height = token.partition("/")
            return weight, size, line_height or None
        if re.fullmatch(r"bold|bolder|[1-9]00", token.lower()):
            weight = token
    return weight, None, None


class _Judge:
    """The findings of one app, collected rule by rule."""

    def __init__(self, spec: Dict[str, str], props: Dict[str, Set[str]]) -> None:
        self.styles: List[TextStyle] = spec_styles(spec)
        self.props = props
        self.chip_em = spec.get("components.code-inline.fontSize", "")
        self.steps = {spec[k] for k in ("text-size.small", "text-size.default", "text-size.large") if k in spec}
        self.weights: Dict[str, List[float]] = {}  # selector -> the sizes it sets anywhere
        self.found: List[Tuple[int, str]] = []

    def _size_ok(self, value: str, rule: _Rule, read: _Read, line: int) -> bool:
        low = value.lower()
        if low in _KEYWORDS or low in ("0", "0px"):
            return True
        if low.endswith("%") and _ROOT_SEL_RE.fullmatch(rule.selector) and low in self.steps:
            return True
        if low == self.chip_em and _CHIP_RE.search(rule.selector):
            read.under = True
            return True
        px = length_px(low)
        if px is None:
            if low.endswith("em"):
                read.under = True
            return False
        read.sizes.append(px)
        read.size_line = line
        return any(abs(s.px - px) < 0.01 and (not s.only or _SCOPE_RE[s.only].search(rule.selector + self._family(rule)))
                   for s in self.styles)

    @staticmethod
    def _family(rule: _Rule) -> str:
        return " ".join(d.value for d in rule.decls if d.prop in ("font", "font-family"))

    def size(self, raw: str, rule: _Rule, read: _Read, line: int) -> None:
        ends = _resolve(raw, self.props)
        if ends is None:
            self.found.append((line, f"font size `{raw[:40]}` cannot be read"))
        elif [e for e in ends if not self._size_ok(e, rule, read, line)]:
            self.found.append((line, f"font size `{raw[:40]}`" + (f" = {', '.join(ends)}" if "var(" in raw else "") + " is not a size of the spec"))

    def weight(self, raw: str, read: _Read, line: int) -> None:
        ends = _resolve(raw, self.props)
        if ends is None:
            self.found.append((line, f"font weight `{raw[:40]}` cannot be read"))
        elif any(e.lower() in ("bold", "bolder") or (e.isdigit() and int(e) >= 700) for e in ends):
            read.weight_line = line

    def line_height(self, raw: str, typed: bool, rule: _Rule, read: _Read, line: int) -> None:
        read.line_height = True
        low = raw.lower()
        if low in _KEYWORDS:
            return
        if low == "normal" and _CONTROL_RE.search(rule.selector):
            return
        if low == "1" and _ICON_RE.search(rule.selector):
            return
        ends = _resolve(raw, self.props)
        if typed or ends is None:
            self.found.append((line, f"line height `{raw[:40]}` " + ("is typed by hand" if typed else "cannot be read")))
            return
        sized = [s for s in self.styles if not read.sizes or any(abs(s.px - px) < 0.01 for px in read.sizes)]
        for end in ends:
            if end == "1" and _ICON_RE.search(rule.selector) or end.lower() == "normal" and _CONTROL_RE.search(rule.selector):
                continue
            try:
                ratio = float(end)
            except ValueError:
                ratio = None
            if ratio is None or not any(s.ratio is not None and abs(s.ratio - ratio) <= _RATIO_SLACK for s in sized):
                self.found.append((line, f"line height `{raw[:40]}` = {end} is not that of the size's style"))
                return

    def read(self, rule: _Rule) -> _Read:
        """Judge the sizes and weights of one rule, then its line heights against them."""
        read = _Read()
        heights: List[Tuple[str, bool, int]] = []
        for d in rule.decls:
            value = _clean(d.value)
            if not value:
                continue
            if d.prop == "font-size":
                self.size(value, rule, read, d.line)
            elif d.prop == "font-weight":
                self.weight(value, read, d.line)
            elif d.prop == "line-height":
                heights.append((value, "var(" not in value, d.line))
            elif d.prop == "font" and value.lower() not in _KEYWORDS:
                self.shorthand(value, rule, read, heights, d.line)
        for value, typed, line in heights:
            self.line_height(value, typed, rule, read, line)
        return read

    def shorthand(self, value: str, rule: _Rule, read: _Read, heights: List[Tuple[str, bool, int]], line: int) -> None:
        ends = _resolve(value, self.props)
        if ends is None:
            self.found.append((line, f"font `{value[:40]}` cannot be read"))
            return
        typed_size, typed_height = _split_font(value)[1:]
        for end in ends:
            weight, size, height = _split_font(end)
            if size is None:
                self.found.append((line, f"font `{value[:40]}` names no size of the spec"))
                return
            if weight:
                self.weight(weight, read, line)
            self.size(size, rule, read, line)
            if height:
                # A height written in the shorthand is hand-typed; one that arrived through a token is not.
                typed = "var(" not in value or (typed_size is not None and "var(" not in (typed_height or "var("))
                heights.append((height, typed, line))

    def judge(self, rules: List[_Rule]) -> List[Tuple[str, int, str]]:
        """(file, line, what) for every finding."""
        reads: List[Tuple[_Rule, _Read]] = []
        out: List[Tuple[str, int, str]] = []
        for rule in rules:
            self.found = []
            reads.append((rule, self.read(rule)))
            out += [(rule.where, line, what) for line, what in self.found]
        sizes: Dict[Tuple[str, str], List[float]] = {}
        for rule, read in reads:
            sizes.setdefault((rule.where, rule.selector), []).extend(read.sizes)
        for rule, read in reads:
            if rule.whole and read.size_line and not read.line_height:
                out.append((rule.where, read.size_line, "sets a size with no line height of that style"))
            if read.weight_line is None:
                continue
            known = read.sizes or ([] if read.under else sizes[(rule.where, rule.selector)])
            if not known or min(known) < _BOLD_PX:
                out.append((rule.where, read.weight_line, "weight 700 on text not set at 22px or more"))
        return out


def _css_rules(css: str, where: str, offset: int = 0) -> Iterator[_Rule]:
    """The declaration blocks of comment-stripped CSS that set a text property."""
    for m in _BLOCK_RE.finditer(css):
        selector = selector_group(m.group(1))
        if "@font-face" in selector:
            continue
        body = m.group(2) + ";"
        decls = [_Decl(d.group(1).lower(), d.group(2), offset + _line_at(css, m.start(2) + d.start()))
                 for d in _ANY_DECL_RE.finditer(body) if d.group(1).lower() in (*_PROPS, "font-family")]
        if any(d.prop in _PROPS for d in decls):
            yield _Rule(selector, decls, where)


def _split_style(text: str, line: int) -> List[_Decl]:
    """The declarations of a `style` value, a `;` inside `${...}` not ending one."""
    decls = []
    for part in re.split(r";(?![^{}]*\})", text):
        prop, sep, value = part.partition(":")
        if sep and prop.strip().lower() in (*_PROPS, "font-family"):
            decls.append(_Decl(prop.strip().lower(), value.strip(), line))
    return decls


def _attr_rules(text: str, where: str) -> Iterator[_Rule]:
    for m in _STYLE_ATTR_RE.finditer(text):
        decls = _split_style(m.group(2), _line_at(text, m.start()))
        if not any(d.prop in _PROPS for d in decls):
            continue
        opening = text[text.rfind("<", 0, m.start()):m.start()]
        tag = _TAG_NAME_RE.search(opening)
        classes = _CLASS_ATTR_RE.search(opening)
        selector = (tag.group(1) if tag else "style") + ("." + ".".join(classes.group(1).split()) if classes else "")
        yield _Rule(selector, decls, where)


def _js_values(expression: str) -> List[str]:
    """The values a JavaScript expression can set; one that is computed stays `${...}`, which reads as unknown."""
    text = expression.strip().rstrip(";").strip()
    whole = _QUOTED_RE.fullmatch(text)
    if whole:
        return [whole.group(2)]
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return [text]
    if "?" in text:
        branches = [m.group(2) for m in _QUOTED_RE.finditer(text.split("?", 1)[1])]
        if len(branches) == 2:
            return branches
    return ["${" + text[:30] + "}"]


def _js_rules(js: str, where: str, offset: int = 0) -> Iterator[_Rule]:
    """The text properties comment-stripped JavaScript sets on an element."""
    def one(prop: str, value: str, pos: int) -> _Rule:
        # The target's name is all a script says about the element: `codeEl`, `tabLabel`, `icon`.
        target = js[js.rfind("\n", 0, pos) + 1:pos]
        return _Rule(target.strip(), [_Decl(prop, value, offset + _line_at(js, pos))], where, whole=False)

    for pattern in _JS_SET_RES:
        for m in pattern.finditer(js):
            prop = _JS_PROPS.get(m.group(1), m.group(1))
            for value in _js_values(m.group(2)):
                yield one(prop, value, m.start())
    for m in _JS_LITERAL_RE.finditer(js):
        yield one(_JS_PROPS[m.group(1) or m.group(2)], m.group(4), m.start())
    for m in _JS_CSSTEXT_RE.finditer(js):
        decls = _split_style(m.group(2), offset + _line_at(js, m.start()))
        if any(d.prop in _PROPS for d in decls):
            yield _Rule("cssText", decls, where)


def _file_rules(path: Path, text: str, where: str) -> Iterator[_Rule]:
    if path.suffix == ".css":
        yield from _css_rules(strip_comments(text, "css"), where)
    elif path.suffix == ".js":
        js = strip_comments(text, "js")
        yield from _js_rules(js, where)
        yield from _attr_rules(js, where)
    else:
        html = strip_comments(text, "html")
        for m in _STYLE_BLOCK_RE.finditer(html):
            yield from _css_rules(strip_comments(m.group(1), "css"), where, _line_at(html, m.start(1)) - 1)
        for m in _SCRIPT_BLOCK_RE.finditer(html):
            yield from _js_rules(strip_comments(m.group(1), "js"), where, _line_at(html, m.start(1)) - 1)
        yield from _attr_rules(html, where)


def _slide_styles(root: Path) -> Tuple[List[str], Optional[str]]:
    """The `[design] slide_styles` paths, and what stopped the declaration being read."""
    data, error = fleet_toml.load_checked(root)
    if error:
        return [], f"could not read .fleet.toml, so no slide stylesheet is left out: {error}"
    design = (data or {}).get("design")
    raw = design.get("slide_styles", []) if isinstance(design, dict) else []
    if not isinstance(raw, list) or not all(isinstance(p, str) and p.strip() for p in raw):
        return [], "[design] slide_styles must be a list of paths"
    return raw, None


def _definitions(texts: List[str]) -> Dict[str, Set[str]]:
    props: Dict[str, Set[str]] = {}
    for text in texts:
        for m in _DEFINE_RE.finditer(text):
            props.setdefault(m.group(1), set()).add(_clean(m.group(2)))
    return props


def _check_type_style(ctx: _ContractsCtx) -> List[dict]:
    if not spec_styles(ctx.spec_light) or not (ctx.css_own.strip() or ctx.markup_own.strip()):
        return [_result(RULE, "NA", "no CSS or markup, or the spec declares no text styles")]
    slides, problem = _slide_styles(ctx.root)
    sites = [problem] if problem else []
    rules: List[_Rule] = []
    exempt: Dict[str, Set[int]] = {}
    for path in ctx.own(ctx.css_files + ctx.html_files + ctx.js_files):
        where, text = rel(ctx.root, path), read_text(path)
        if any(fnmatch.fnmatchcase(where, pattern) for pattern in slides):
            continue
        rules += _file_rules(path, text, where)
        kinds = {".css": ("css",), ".js": ("js",)}.get(path.suffix, ("html", "css"))
        for kind in kinds:
            marks = exemptions(text, kind, RULE)
            exempt.setdefault(where, set()).update(marks.reasons)
            sites += [f"{where}:{line} {RULE}-exempt marker without a reason" for line in sorted(marks.bare)]
    judge = _Judge(ctx.spec_light, _definitions([ctx.css_all, ctx.markup_own]))
    sites += sorted({f"{where}:{line} {what}" for where, line, what in judge.judge(rules)
                     if line not in exempt.get(where, ())})
    if not sites:
        return [_result(RULE, "PASS", "every size, line height and weight is a text style of the spec")]
    more = f" (showing 6 of {len(sites)})" if len(sites) > 6 else ""
    return [_result(RULE, "WARN", f"{len(sites)} text style(s) off the spec (design.md Typography): "
                    + "; ".join(sites[:6]) + more)]
