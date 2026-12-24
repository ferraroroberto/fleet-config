"""Which design rule is enforced by which check, read from the spec's own tags.

`design.md` and `design.dark.md` mark every rule: `[lint: <check id>]` when the
gate enforces it, `[review]` when it needs an eye. A tag covers the text back to
the previous tag in the same block, so one bullet can hold both kinds. A block is
a paragraph or a bullet of the body outside `## Overview`; in the frontmatter it
is a top-level token group or one `components` entry, tagged in its `#` comment.
Text after the last tag of a block carries none, and is reported as untagged.

`review_checklist` prints the `review` pile, the list `/issue-finish` walks when
a screen changes. An untagged rule is in it too: nothing says a check covers it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator, List, Optional, Sequence, Tuple

UNTAGGED = "untagged"
REVIEW = "review"
_TAG_RE = re.compile(r"`?\[(?:lint: (?P<ids>[^\]]+)|(?P<review>review))\]`?")
_META_KEYS = frozenset({"name", "version", "description"})
_KEY_RE = re.compile(r"^(?P<indent> *)(?P<key>[\w-]+):")
# What may trail a sentence without being a rule of its own.
_NOISE_RE = re.compile(r"[\s.,;:)*#—-]*")


@dataclass(frozen=True)
class SpecRule:
    """One tagged stretch of the spec; `checks` is empty for `review` and `untagged`."""

    section: str
    line: int
    kind: str
    checks: Tuple[str, ...]
    text: str


def _segments(section: str, line: int, text: str) -> Iterator[SpecRule]:
    """Split one block at its tags; what follows the last tag is untagged."""
    pos = 0
    for m in _TAG_RE.finditer(text):
        body = " ".join(text[pos:m.start()].split())
        at = line + text.count("\n", 0, pos)
        ids = tuple(i.strip() for i in (m.group("ids") or "").split(",") if i.strip())
        yield SpecRule(section, at, "lint" if ids else REVIEW, ids, body)
        pos = m.end()
    rest = " ".join(text[pos:].split())
    if not _NOISE_RE.fullmatch(rest):
        yield SpecRule(section, line + text.count("\n", 0, pos), UNTAGGED, (), rest)


def _frontmatter(lines: Sequence[str], end: int) -> Iterator[SpecRule]:
    group = ""
    for i in range(1, end):
        m = _KEY_RE.match(lines[i])
        if not m:
            continue
        top = not m.group("indent")
        if top:
            group = m.group("key")
        if group in _META_KEYS or not (top or group == "components"):
            continue
        section = "Tokens: " + (group if top else f"components.{m.group('key')}")
        if top and group == "components":
            continue  # each entry carries its own tag
        # One line of values is one rule: each of its tags stands for the whole line.
        text = " ".join(_TAG_RE.sub("", lines[i]).split())
        kinds = [(s.kind, s.checks) for s in _segments(section, i + 1, lines[i]) if s.kind != UNTAGGED]
        for kind, checks in kinds or [(UNTAGGED, ())]:
            yield SpecRule(section, i + 1, kind, checks, text)


def _blocks(lines: Sequence[str], start: int) -> Iterator[Tuple[str, int, str]]:
    """(section, 1-based line, text) for every paragraph and bullet of the body."""
    section, buf, at = "", [], 0
    for i in range(start, len(lines) + 1):
        line = lines[i] if i < len(lines) else ""
        heading = line.startswith("#")
        if buf and (not line.strip() or heading or line.startswith("- ")):
            yield section, at, "\n".join(buf)
            buf = []
        if heading:
            section = line.lstrip("# ").strip()
        elif line.strip():
            if not buf:
                at = i + 1
            buf.append(line)


def spec_rules(text: str) -> List[SpecRule]:
    """Every rule of a spec file, in order. A file with no frontmatter has only its body."""
    lines = text.splitlines()
    end = lines.index("---", 1) if lines[:1] == ["---"] and "---" in lines[1:] else -1
    rules = list(_frontmatter(lines, end)) if end > 0 else []
    for section, at, block in _blocks(lines, end + 1):
        if section != "Overview":
            rules.extend(_segments(section, at, block))
    return rules


def review_checklist(text: str, match: Optional[Sequence[str]] = None) -> str:
    """Every rule no check enforces, as Markdown under its section headings.

    `match` keeps the rules whose section or text names one of the terms, for a
    change that touches a few components only.
    """
    terms = [t.lower() for t in match or ()]
    out: List[str] = []
    section = ""
    for rule in spec_rules(text):
        if rule.kind == "lint":
            continue
        if terms and not any(t in f"{rule.section} {rule.text}".lower() for t in terms):
            continue
        if rule.section != section:
            section = rule.section
            out.append(f"\n## {section}")
        out.append(f"- L{rule.line}: {rule.text.removeprefix('- ')}")
    return "\n".join(out).strip()
