"""The `<rule>-exempt: <reason>` marker: one declared exception, in a CSS, JS or HTML comment.

A marker covers the lines its comment sits on. A comment with no code on its own
lines also covers the first line of code below it, so a longer reason can stand
above the definition; a trailing comment never reaches the next line. The reason
is what follows the colon; a marker with none exempts nothing and is a finding.

Every contract with an exception reads it through here and passes its own rule
name, so the shape is the one the scaffold's ratchets use. It reads the original
text: `build_ctx` strips the comments before a contract sees the source.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Set, Tuple

from .css import comment_spans

_NON_NEWLINE_RE = re.compile(r"[^\n]")
_COMMENT_EDGE_RE = re.compile(r"(?:\*/|-->)\s*$|^\s*\*+(?!/)", re.M)


@dataclass
class Exemptions:
    """The markers of one rule in one file, by 1-based line."""

    reasons: Dict[int, str] = field(default_factory=dict)
    bare: Set[int] = field(default_factory=set)
    # The first code line under a marker that stands on lines of its own, for a
    # contract that lets one marker cover the whole declaration opening there.
    below: Dict[int, str] = field(default_factory=dict)


def _blank(text: str, spans: List[Tuple[int, int]]) -> str:
    out, pos = [], 0
    for start, end in spans:
        out += [text[pos:start], _NON_NEWLINE_RE.sub(" ", text[start:end])]
        pos = end
    return "".join(out) + text[pos:]


def blank_comments(text: str, kind: str) -> str:
    """`text` with every comment blanked to spaces, so an offset or a line still matches the original."""
    return _blank(text, comment_spans(text, kind))


def exemptions(text: str, kind: str, rule: str) -> Exemptions:
    """The `<rule>-exempt:` markers in the comments of `text` (`kind` is `css`, `js` or `html`)."""
    marker = re.compile(rf"(?<![\w-]){re.escape(rule)}-exempt:(.*)", re.S)
    spans = comment_spans(text, kind)
    source, code = text.split("\n"), _blank(text, spans).split("\n")
    found = Exemptions()
    for start, end in spans:
        m = marker.search(text, start, end)
        if not m:
            continue
        reason = " ".join(_COMMENT_EDGE_RE.sub(" ", m.group(1)).split())
        first, last = text.count("\n", 0, start), text.count("\n", 0, end)
        if not re.search(r"\w", reason):
            found.bare.add(text.count("\n", 0, m.start()) + 1)
            continue
        covered = list(range(first, last + 1))
        if not any(code[i].strip() for i in covered):
            below = last + 1
            while below < len(code) and source[below].strip() and not code[below].strip():
                below += 1  # the rest of the same comment block
            covered.append(below)
            found.below[below + 1] = reason
        found.reasons.update({i + 1: reason for i in covered})
    return found
