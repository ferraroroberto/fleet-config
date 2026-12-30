"""The standard dispatch brief's worker wording, read from its one home.

`.claude/skills/chief/dispatch-brief.md` holds the channel declaration as a
quote and the numbered rules every brief carries. A rule's first paragraph is
addressed to the worker; text starting `*For the chief:*` is not. A drained
lane's brief is built from these, so it cannot hold a second copy that drifts.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List

DISPATCH_BRIEF = Path(__file__).resolve().parents[3] / ".claude" / "skills" / "chief" / "dispatch-brief.md"
# The bullets every composed brief (drained or queued) adds after the standard rules.
LANE_RULES = Path(__file__).with_name("lane_rules.md")

_CHIEF_ONLY = "*For the chief:*"
# The numbered list runs from "1." to the first bold paragraph after it.
_RULE_LIST = re.compile(r"^1\. .*?(?=^\*\*A )", re.MULTILINE | re.DOTALL)
_RULE_START = re.compile(r"^\d+\. ", re.MULTILINE)
_QUOTE = re.compile(r"(?:^>.*\n)+", re.MULTILINE)


def _one_line(paragraph: str) -> str:
    return " ".join(paragraph.split())


def channel_declaration(text: str) -> str:
    """The quoted "where further instructions come from" block, one line per paragraph."""
    quote = _QUOTE.search(text)
    if quote is None:
        raise ValueError("dispatch-brief.md has no quoted channel declaration")
    body = "\n".join(line[1:].strip() for line in quote.group(0).splitlines())
    return "\n\n".join(_one_line(p) for p in body.split("\n\n"))


def worker_rules(text: str) -> List[str]:
    """Each numbered rule's worker wording, in order; chief-only rules are left out."""
    block = _RULE_LIST.search(text)
    if block is None:
        raise ValueError("dispatch-brief.md has no numbered rule list")
    rules = [_one_line(item.split("\n\n")[0]) for item in _RULE_START.split(block.group(0)) if item.strip()]
    return [rule for rule in rules if not rule.startswith(_CHIEF_ONLY)]


def render(template: str, source: Path = DISPATCH_BRIEF) -> str:
    """`template` with `__CHANNEL__` and `__STANDARD_RULES__` filled from the standard brief, and
    `__LANE_RULES__` from `lane_rules.md`."""
    text = source.read_text(encoding="utf-8")
    numbered = "\n".join(f"{n}. {rule}" for n, rule in enumerate(worker_rules(text), start=1))
    return (template.replace("__CHANNEL__", channel_declaration(text)).replace("__STANDARD_RULES__", numbered)
            .replace("__LANE_RULES__", LANE_RULES.read_text(encoding="utf-8").rstrip()))


_KEEP_GATE_MARKER = "in place of rule 8:**"
# A brief that already says which way the plan gate goes keeps its own wording.
_GATE_STANCE = re.compile(r"\bno plan gate\b|\bplan gate (?:applies|stays)\b|\bplan gate is waived\b", re.IGNORECASE)


def no_plan_gate_rule(text: str) -> str:
    """The worker wording of the no-plan-gate rule (the default), from the numbered list."""
    for rule in worker_rules(text):
        if rule.startswith("**No plan gate"):
            return rule
    raise ValueError("dispatch-brief.md has no no-plan-gate rule")


def keep_plan_gate_rule(text: str) -> str:
    """The paragraph a `dispatch --plan-gate` brief carries in place of the no-plan-gate rule."""
    _, found, tail = text.partition(_KEEP_GATE_MARKER)
    quote = _QUOTE.search(tail) if found else None
    if quote is None:
        raise ValueError("dispatch-brief.md has no keep-the-plan-gate paragraph")
    return _one_line("\n".join(line[1:].strip() for line in quote.group(0).splitlines()))


def with_plan_gate_stance(brief: str, keep_gate: bool, source: Path = DISPATCH_BRIEF) -> str:
    """`brief` plus its plan-gate stance: no gate by default, the gate when `keep_gate`.

    A brief that already states a stance is left alone unless `keep_gate` overrides it; the
    standard no-gate rule is removed first so the override never contradicts itself.
    """
    text = source.read_text(encoding="utf-8")
    waiver = no_plan_gate_rule(text)
    if keep_gate:
        keep = keep_plan_gate_rule(text)
        if keep in brief:
            return brief
        numbered = re.compile(r"^(?:\d+\. )?" + re.escape(waiver) + r"\n?", re.MULTILINE)
        return numbered.sub("", brief).rstrip() + "\n\n" + keep + "\n"
    if waiver in brief or _GATE_STANCE.search(brief):
        return brief
    return brief.rstrip() + "\n\n" + waiver + "\n"
