"""Skill-text rules pinned as acceptance checks.

No skill deletes an index.lock or merge-commits a PR, every skill link into
`docs/` resolves, and an operator-typed `/compact` is never gated. Wording a
skill merely has to contain is not pinned here.
"""
from __future__ import annotations

import json
import re
from typing import Tuple

from acceptance.shared import REPO, _Checker, remove_dir

# Sentence-level scan for an instruction to delete a git lock. A sentence that
# mentions a lock is flagged when a delete verb in it is not preceded, within
# a short window, by a negation ("never delete", "no delete") or by a human
# actor ("a human ... removes it") -- the two legitimate ways a skill talks
# about removing one. Heuristic on purpose: it pins the shape the drift took
# (#1243's "report it as a stale lock, delete it, retry"), not English at large.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n\s*[-*]\s+|\n\n")
_LOCK_RE = re.compile(r"index\.lock|\blocks?\b", re.IGNORECASE)
_DELETE_VERB_RE = re.compile(
    r"\b(delete[sd]?|deleting|remov(?:e|es|ed|ing)|rm|clear(?:s|ed|ing)?|unlink)\b|stale-cleared",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(r"\b(never|not|no|don't|nothing|neither|nor|without|cannot)\b", re.IGNORECASE)
# How far back from a delete verb a negation or "human" still governs it.
_VERB_GOVERNOR_WINDOW = 60
# `gh pr merge ... --merge` (a merge commit); `--merged` is a different flag.
_MERGE_COMMIT_RE = re.compile(r"gh pr merge[^\n`]*--merge\b(?!d)")


def _lock_delete_instructions(text: str) -> list[str]:
    """Return every sentence in `text` that tells its reader to delete a lock."""
    hits = []
    for sentence in _SENTENCE_SPLIT_RE.split(text):
        if not sentence or not _LOCK_RE.search(sentence):
            continue
        for verb in _DELETE_VERB_RE.finditer(sentence):
            before = sentence[max(0, verb.start() - _VERB_GOVERNOR_WINDOW):verb.start()]
            if not _NEGATION_RE.search(before) and "human" not in before.lower():
                hits.append(" ".join(sentence.split())[:160])
                break
    return hits


def _skill_git_rules_check() -> Tuple[int, int]:
    """No skill tells an agent to delete an index.lock or merge-commit a PR
    (fleet-config#1243).

    Global CLAUDE.md: "Report a lock, never delete one -- it is another
    process's file" (#667), and the pipeline squash-merges. Both drifted into
    skill prose that runs unattended -- `/cleanup-fleet-all` deleted stale
    locks and `/issue-finish` merged with `--merge` -- so the drift executed
    rather than merely reading wrong. Scans every skill markdown file and the
    workflow scripts; the scanner itself is pinned against fixed sentences so
    a loosened heuristic can't pass by matching nothing. Returns the failure
    count.
    """
    check = _Checker()

    check("skill git rules: the scanner flags a delete-the-lock instruction",
          bool(_lock_delete_instructions(
              "Older than 5 minutes -> report it by name and age as a stale lock, delete it, retry the pull.")))
    check("skill git rules: the scanner passes a prohibition and a human-actor clause",
          not _lock_delete_instructions(
              "**Never delete a lock from this skill**. The fix is a human confirming the "
              "holder is dead, then removing it."))
    check("skill git rules: the merge-commit pattern ignores --merged",
          bool(_MERGE_COMMIT_RE.search("`gh pr merge 12 --merge`"))
          and not _MERGE_COMMIT_RE.search("`gh pr merge 12 --squash`; git branch --merged main"))

    files = sorted(
        [p for root in ("skills", ".claude/skills") for p in (REPO / root).rglob("*.md")]
        + list((REPO / ".claude" / "workflows").glob("*.js"))
    )
    lock_hits, merge_hits = [], []
    for path in files:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(REPO).as_posix()
        lock_hits += [f"{rel}: {s}" for s in _lock_delete_instructions(text)]
        merge_hits += [f"{rel}: {m.group(0)}" for m in _MERGE_COMMIT_RE.finditer(text)]

    check(f"skill git rules: no skill instructs deleting an index.lock ({len(files)} files)",
          not lock_hits, "\n".join(lock_hits))
    check("skill git rules: every `gh pr merge` squash-merges, none uses --merge",
          not merge_hits, "\n".join(merge_hits))

    return check.failures, check.total


def _manual_compact_never_gated_check() -> Tuple[int, int]:
    """An operator-typed `/compact` is never intercepted (fleet-config#1052).

    `chief_ops.py self-compact`'s refusals gate only the chief's *automatic*
    trigger. Nothing may stand between the operator and a manual compaction:
    no `PreCompact` hook is wired (one could block it), and every hook wired
    on the prompt path lets a bare `/compact` through untouched. Returns
    (failures, total)."""
    import tempfile as _tempfile

    from acceptance.shared import run

    check = _Checker()
    wired: set = set()
    for rel in ("settings.template.json", "codex-hooks.json"):
        data = json.loads((REPO / rel).read_text(encoding="utf-8"))
        check(f"manual compact: {rel} wires no PreCompact hook",
              not data.get("hooks", {}).get("PreCompact"))
        for event in ("UserPromptSubmit", "UserPromptExpansion"):
            for block in data.get("hooks", {}).get(event, []):
                for hook in block.get("hooks", []):
                    command = str(hook.get("command", ""))
                    found = re.search(r"-Hook\s+(\w+)", command) or re.search(r"hooks/(\w+)\.py", command)
                    if found:
                        wired.add(found.group(1))
    check("manual compact: the prompt-path hook set was found", bool(wired))
    state = _tempfile.mkdtemp(prefix="manual_compact_")
    try:
        for hook in sorted(wired):
            for prompt in ("/compact", "/compact keep the in-flight lanes"):
                code, out, _err = run(hook, {"hook_event_name": "UserPromptSubmit", "prompt": prompt,
                                             "session_id": "manual-compact", "cwd": str(REPO)},
                                      extra_env={"CLAUDE_HOOKS_STATE_DIR": state})
                check(f"manual compact: {hook} lets {prompt!r} through (exit 0, no block)",
                      code == 0 and '"block"' not in out and '"deny"' not in out)
    finally:
        remove_dir(state)
    return check.failures, check.total


_SKILL_REPO_ROOT = "E:/automation/fleet-config/"  # no-drive-path-exempt: the absolute home skills link repo files by
_SKILL_DOC_ROOT = _SKILL_REPO_ROOT + "docs/"


def _skill_doc_link_problems(rel: str, text: str, exists) -> list[str]:
    """Markdown links in skill text that reach `docs/` the way a skill cannot follow.

    A skill is loaded through a junction in each agent's skills dir and runs from
    any repo, so `../../docs/x.md` resolves against the junction and a bare
    `docs/x.md` against the working repo -- both land outside fleet-config. A
    link into `docs/` must therefore be `_SKILL_DOC_ROOT` plus a path that
    `exists` (given relative to the repo root), and any other `_SKILL_REPO_ROOT`
    link (a skill's branch sibling file) must exist too. Fenced code is skipped.
    """
    from acceptance.architecture_guards import _FENCE_RE, _MD_LINK_RE

    problems: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for target in _MD_LINK_RE.findall(line):
            path = target.split("#", 1)[0]
            if path.startswith(_SKILL_REPO_ROOT):
                if not exists(path[len(_SKILL_REPO_ROOT):]):
                    problems.append(f"{rel}: {target} (no such doc)")
            elif re.match(r"^(\.\./)*docs/", path):
                problems.append(f"{rel}: {target} (relative)")
    return problems


def _skill_doc_links_check() -> Tuple[int, int]:
    """Every skill link into `docs/` is absolute, and every absolute link resolves (fleet-config#1743).

    Relative `../../docs/...` links in SKILL.md resolved against the skills-dir
    junction, so every lane in another repo failed its capability-preflight
    read. Scans all markdown under `skills/` and `.claude/skills/`; the scanner
    is pinned against fixed samples so it cannot go green by matching nothing.
    Returns (failures, total).
    """
    check = _Checker()
    root = _SKILL_DOC_ROOT
    docs = {"docs/a.md", "docs/skills/b.md", "skills/x/branch.md"}.__contains__

    sample = "\n".join([
        f"[ok]({root}a.md#x) [ok2]({root}skills/b.md) [sib]({_SKILL_REPO_ROOT}skills/x/branch.md)",
        f"[gone]({root}gone.md) [up](../../docs/a.md) [deep](../../../docs/a.md) [bare](docs/a.md)",
        f"[gone-sib]({_SKILL_REPO_ROOT}skills/x/gone.md)",
        "[sibling](../issue-start/SKILL.md) [web](https://x.test/docs/a.md)",
        "```",
        "[fenced](../../docs/a.md)",
        "```",
    ])
    found = _skill_doc_link_problems("skills/x/SKILL.md", sample, docs)
    check(
        "skill doc links: relative and dead links are reported, absolute, sibling, external and fenced ones are not",
        found == [
            f"skills/x/SKILL.md: {root}gone.md (no such doc)",
            "skills/x/SKILL.md: ../../docs/a.md (relative)",
            "skills/x/SKILL.md: ../../../docs/a.md (relative)",
            "skills/x/SKILL.md: docs/a.md (relative)",
            f"skills/x/SKILL.md: {_SKILL_REPO_ROOT}skills/x/gone.md (no such doc)",
        ],
        str(found),
    )

    files = sorted(p for top in ("skills", ".claude/skills") for p in (REPO / top).rglob("*.md"))
    problems: list[str] = []
    for path in files:
        problems += _skill_doc_link_problems(
            path.relative_to(REPO).as_posix(),
            path.read_text(encoding="utf-8"),
            lambda sub: (REPO / sub).is_file(),
        )
    check(
        f"skill doc links: every skill link into docs/ is absolute and every absolute link exists ({len(files)} files)",
        not problems,
        "\n".join(problems),
    )
    return check.failures, check.total
