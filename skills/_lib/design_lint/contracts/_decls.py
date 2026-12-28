"""Declaration-level CSS reading shared by the contracts that judge a value where it is used."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator, List

from ..exemptions import blank_comments

_OPAQUE_RE = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|url\([^)\"']*\)")
_DECL_RE = re.compile(r"\s*(-{0,2}[A-Za-z][\w-]*)\s*:(.*)", re.S)


@dataclass(frozen=True)
class Declaration:
    prop: str
    value: str
    selector: str
    line: int
    block: int = 0  # offset of the `{` that opens the rule


def declarations(text: str) -> Iterator[Declaration]:
    """Every declaration in a stylesheet with the selector it sits under, nesting included."""
    code = blank_comments(text, "css")
    plain = _OPAQUE_RE.sub(lambda m: " " * len(m.group(0)), code)
    preludes: List[str] = []
    opened: List[int] = []
    pos = 0
    for delim in re.finditer(r"[{};]", plain):
        m = _DECL_RE.fullmatch(plain, pos, delim.start())
        if m and delim.group() != "{":
            selector = " ".join(p.strip() for p in preludes if not p.strip().startswith("@"))
            prop = m.group(1) if m.group(1).startswith("--") else m.group(1).lower()
            yield Declaration(prop, " ".join(m.group(2).split()), selector,
                              text.count("\n", 0, m.start(1)) + 1, opened[-1] if opened else 0)
        elif delim.group() == "{":
            preludes.append(code[pos:delim.start()])
            opened.append(delim.start())
        if delim.group() == "}" and preludes:
            preludes.pop()
            opened.pop()
        pos = delim.end()


def split(value: str, separator: str) -> List[str]:
    """`value` split on `separator` outside parentheses."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(value):
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if ch == separator and depth == 0:
            parts.append(value[start:i])
            start = i + 1
    parts.append(value[start:])
    return [p.strip() for p in parts if p.strip()]


def words(value: str) -> List[str]:
    """`value` split on whitespace outside parentheses."""
    return split(re.sub(r"\s", " ", value), " ")


def call_end(value: str, opened: int) -> int:
    """The index of the `)` closing the call whose arguments start at `opened`."""
    depth = 1
    for i in range(opened, len(value)):
        depth += {"(": 1, ")": -1}.get(value[i], 0)
        if not depth:
            return i
    return len(value)
