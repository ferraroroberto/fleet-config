"""Refuse a public GitHub post that names a private repo.

A private repo's name is private, and GitHub keeps the edit history of a post,
so a name redacted afterwards stays readable. On a public repo private repos
are counted, never named.

`refusal()` is asked by `secret_scan_guard`'s publish sink, which every harness
already wires. A post to a repo on the private listing passes. Any other
target (public, somebody else's, or one the hook cannot pin down) has its title
and body checked, and a match is refused with a count, never the names. A
listing that cannot be read refuses every post with its own message, because
neither the target nor the text can then be judged.

A name counts as a whole word, case-insensitively, alone or inside
`owner/name`, `name#N`, a path or a `-wt-N` worktree folder. A short name that
is one plain word (`notes`), or one listed in `private_name_allow`, reads as
prose on its own, so it counts only as `owner/name` or `name#N`.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Callable, Collection, FrozenSet, List, Optional, Sequence, Tuple

import _lib

from private_names import listing, posts

ORIGIN_TIMEOUT_S = 10
# Letters only and at most this long: an everyday word far more often than a repo.
PLAIN_WORD_MAX = 8

_LEFT = r"(?<![\w-])(?<!\w\.)"
# Not a longer name (`x-api`), nor a file or a domain (`x.py`, `x.com`); `x.git` and `x-wt-12` are the repo.
_RIGHT = r"(?:(?=-wt-\d)|(?![\w-]|\.(?!git\b)\w))"


def named_repos(text: str, private: Collection[str], allow: Sequence[str] = ()) -> FrozenSet[str]:
    """The private slugs that `text` names."""
    allowed = {name.lower() for name in allow}
    found = set()
    for slug in private:
        name = slug.split("/")[-1]
        plain = name in allowed or (name.isalpha() and len(name) <= PLAIN_WORD_MAX)
        word = re.escape(name)
        forms = [_LEFT + re.escape(slug) + _RIGHT, _LEFT + word + r"#\d"]
        if not plain:
            forms.append(_LEFT + word + _RIGHT)
        if re.search("|".join(forms), text, re.IGNORECASE):
            found.add(slug)
    return frozenset(found)


def _settings() -> Tuple[bool, Sequence[str]]:
    """`(on, allowed names)`; an unreadable registry keeps the rule on with no allows."""
    try:
        globals_ = _lib.load_registry().globals
    except (OSError, ValueError) as exc:
        _lib.logger.info("ℹ️ private_names: projects.toml unreadable (%s); the rule stays on", exc)
        return True, ()
    return globals_.private_name_guard, globals_.private_name_allow


def _target(post: posts.Post) -> Optional[str]:
    """The post's `owner/name`, or None when it is not known."""
    if post.slug or post.slug_unknown or post.cwd is None:
        return post.slug
    try:
        res = _lib.run_git(["-C", str(post.cwd), "remote", "get-url", "origin"], timeout=ORIGIN_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    return posts.slug_of(res.stdout) if res.returncode == 0 else None


def _published(post: posts.Post, read_body: Callable[[Path], Optional[str]]) -> str:
    parts: List[str] = list(post.texts)
    for path in post.files:
        body = read_body(path) or ""
        # A JSON `--input` file writes a line break as `\n`, which would glue onto the next word.
        parts.append(re.sub(r"\\[nrt]", " ", body) if path.suffix == ".json" else body)
    return "\n".join(parts)


def refusal(cmd: str, base: Path, read_body: Callable[[Path], Optional[str]]) -> Optional[str]:
    """Why `cmd` may not post, or None when it may."""
    found = posts.find_posts(cmd, base)
    if not found:
        return None
    enabled, allow = _settings()
    if not enabled:
        return None
    private, why = listing.private_repos()
    if private is None:
        return ("Blocked: repo visibility unknown. This command posts to GitHub, and the list of private repos "
                f"could not be read ({why}), so whether the post names one on a public repo is not established. "
                "This is not a finding about the text. Check `gh auth status` and retry; if the check itself is "
                "broken, the owner can set `private_name_guard = false` under [global] in hooks/projects.toml.")
    named: FrozenSet[str] = frozenset()
    for post in found:
        names = named_repos(_published(post, read_body), private, allow)
        # The target costs a git spawn, so it is asked only for a post that names one.
        if names and _target(post) not in private:
            named |= names
    if not named:
        return None
    return (f"Blocked: this post names {len(named)} private repo(s), and its target is not a private repo. A private "
            "repo's name is private information, and GitHub keeps the edit history, so it cannot be taken back. "
            "Count them instead (\"3 private repos\") and retry. `gh repo list --visibility private` shows which "
            "names to look for. A body built inside the command is judged with the whole command, so if the name is "
            "only in a path there, write the body to a file and post it alone with --body-file.")
