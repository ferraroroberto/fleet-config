"""The `gh` posts in a shell command: which repo each targets and what it publishes.

A value the hook can read literally is taken as it is. One the shell builds at
run time (`$(…)`, a heredoc, a pipe, an unknown variable) makes the post
`opaque`: the whole command is then its text, because whatever it publishes was
written somewhere in that command. Simple `NAME=value` assignments are followed.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import _lib
from secret_scan import shell_paths

_CONTINUATION_RE = re.compile(r"[\\`]\r?\n")
_PS_HERESTRING_RE = re.compile(r"@(['\"])\r?\n.*?\n\1@", re.DOTALL)
_POST_RE = re.compile(
    r"(?<![\w.-])gh(?:\.exe)?[\"']?\s+(?P<globals>(?:(?:-R|--repo)[ =]\S+\s+)*)"
    r"(?:(?:issue|pr)\s+(?:create|new|comment|edit|review)|(?P<api>api))(?=\s|$)")
_BODY_FLAG_RE = re.compile(r"(?<!\S)(?:--(?:body|title|body-file|field|raw-field|input)\b|-[btFf])")
# A word glues its quoted runs together; an unquoted separator ends the call.
_WORD = r"""(?:[^\s'";|&()]+|'[^']*'|"(?:\\.|[^"\\])*"|['"(])+"""
_TOKEN_RE = re.compile(r"[\n;|&)]|" + _WORD, re.DOTALL)
_PIECE_RE = re.compile(r"""'(?P<single>[^']*)'|"(?P<double>(?:\\.|[^"\\])*)"|(?P<bare>[^'"]+|['"])""", re.DOTALL)
_ASSIGN_RE = re.compile(
    r"(?:^|[\n;&|(]|\bexport\s)\s*\$?(?P<name>[A-Za-z_]\w*)\s*=\s*(?P<value>" + _WORD + ")", re.DOTALL)
_VAR_RE = re.compile(r"\$(?:\{(?:env:)?(\w+)\}|(?:env:)?([A-Za-z_]\w*))", re.IGNORECASE)
_RUNTIME_RE = re.compile(r"(?<!\\)(?:\$[A-Za-z_({]|`)")
_SEGMENT_RE = re.compile(r"[\n;|&]+")
_PRINTED_FILE_RE = re.compile(
    r"(?:\b(?:cat|type|gc|Get-Content)\s+(?:-(?:Raw|Path|LiteralPath)\s+)*|(?<!<)<\s*)(" + _WORD + ")",
    re.IGNORECASE | re.DOTALL)
_SLUG_RE = re.compile(r"(?:^|[/:])([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/(?:issues|pull)/.*)?/?$")
_ENDPOINT_RE = re.compile(r"(?:^|/)repos/(.+?)/(?:issues|pulls)(?=[/?]|$)")
_PLACEHOLDER_RE = re.compile(r"^(?:\{owner\}|:owner)/(?:\{repo\}|:repo)$")

_TEXT_FLAGS = {"-b": "text", "--body": "text", "-t": "text", "--title": "text",
               "-F": "file", "--body-file": "file", "-R": "repo", "--repo": "repo"}
_API_FLAGS = {"-f": "raw", "--raw-field": "raw", "-F": "field", "--field": "field", "--input": "file",
              "-X": "method", "--method": "method", "-H": "skip", "--header": "skip", "-q": "skip", "--jq": "skip",
              "-t": "skip", "--template": "skip", "--hostname": "skip", "-p": "skip", "--preview": "skip",
              "--cache": "skip"}
# Git Bash mounts this on the user's temp folder, which no Windows path rule knows.
# security-exempt: a prefix compared with a path another command names; nothing is written there
MSYS_TMP = "/tmp/"
_WRITE_METHODS = {"POST", "PATCH", "PUT"}


@dataclass
class Post:
    """One `gh` write: its repo (None: the cwd's origin), its texts and its body files."""

    cwd: Optional[Path]
    slug: Optional[str] = None
    slug_unknown: bool = False
    texts: List[str] = field(default_factory=list)
    files: List[Path] = field(default_factory=list)
    opaque: bool = False


def slug_of(text: str) -> Optional[str]:
    """`owner/name`, lowercased, from a slug, a GitHub URL or a git remote; else None."""
    match = _SLUG_RE.search(text.strip())
    return f"{match.group(1)}/{match.group(2)}".lower() if match else None


def _literal(word: str, names: Dict[str, str]) -> Tuple[str, bool]:
    """`(value, built at run time)` for one shell word, known variables filled in."""

    def variable(match: "re.Match[str]") -> str:
        name = match.group(1) or match.group(2)
        return names.get(name.lower(), os.environ.get(name, match.group(0)))

    out, runtime = [], word.startswith("(")
    for match in _PIECE_RE.finditer(word):
        if match.group("single") is not None:
            out.append(match.group("single"))
            continue
        quoted = match.group("double")
        piece = _VAR_RE.sub(variable, match.group("bare") if quoted is None else quoted)
        runtime = runtime or bool(_RUNTIME_RE.search(piece))
        out.append(piece)
    return "".join(out), runtime


def _assignments(text: str) -> Dict[str, str]:
    names: Dict[str, str] = {}
    for match in _ASSIGN_RE.finditer(text):
        names[match.group("name").lower()] = _literal(match.group("value"), names)[0]
    return names


def _cwd_at(text: str, base: Path, names: Dict[str, str]) -> Optional[Path]:
    """The directory after every `cd`-like segment of `text`; None when one is unreadable."""
    current: Optional[Path] = base
    for segment in _SEGMENT_RE.split(text):
        words = [_literal(w, names)[0] for w in _TOKEN_RE.findall(segment)]
        verb = words[0].lower() if words else ""
        if verb in shell_paths.CD_VERBS or verb in shell_paths.POP_VERBS:
            current = shell_paths.follow_cd(words, current)
    return current


def _resolve(raw: str, base: Optional[Path]) -> Optional[Path]:
    if sys.platform == "win32" and raw.startswith(MSYS_TMP):
        return Path(tempfile.gettempdir()) / raw[len(MSYS_TMP):]
    return shell_paths.resolve(raw, base)


def _call_words(text: str) -> List[str]:
    words: List[str] = []
    for token in _TOKEN_RE.findall(text):
        if token in "\n;|&)":
            break
        words.append(token)
    return words


class _Reader:
    """Walks one call's words into a `Post`."""

    def __init__(self, post: Post, names: Dict[str, str], api: bool) -> None:
        self.post, self.names, self.api = post, names, api
        self.flags = _API_FLAGS if api else _TEXT_FLAGS
        self.method: Optional[str] = None
        self.endpoint: Optional[str] = None
        self.carries = False

    def _file(self, raw: str, runtime: bool) -> None:
        path = None if runtime else _resolve(raw, self.post.cwd)
        if path is None:
            self.post.opaque = True
        else:
            self.post.files.append(path)

    def _option(self, kind: str, raw: str) -> None:
        value, runtime = _literal(raw, self.names)
        if kind == "repo":
            self.post.slug = None if runtime else slug_of(value)
            self.post.slug_unknown = self.post.slug is None
        elif kind == "method":
            self.method = value.upper()
        elif kind != "skip":
            self.carries = True
            text = value.split("=", 1)[-1] if kind in ("raw", "field") else value
            if kind == "file" or (kind == "field" and text.startswith("@")):
                self._file(text.lstrip("@") if kind == "field" else text, runtime)
            else:
                self.post.texts.append(text)
                self.post.opaque = self.post.opaque or runtime

    def _positional(self, raw: str) -> None:
        value, runtime = _literal(raw, self.names)
        if self.api and self.endpoint is None:
            self.endpoint = value
        elif not self.api and "github.com/" in value and not runtime:
            self.post.slug = self.post.slug or slug_of(value)

    def read(self, words: List[str]) -> None:
        i = 0
        while i < len(words):
            word = words[i]
            i += 1
            if not word.startswith("-"):
                self._positional(word)
                continue
            name, eq, attached = word.partition("=")
            if name not in self.flags and not word.startswith("--") and word[:2] in self.flags:
                name, eq, attached = word[:2], "=", word[2:].lstrip("=")
            if name not in self.flags:
                continue
            if not eq:
                attached = words[i] if i < len(words) else ""
                i += 1
            self._option(self.flags[name], attached)

    def is_api_write(self) -> bool:
        """True for a write to an issue, PR or comment endpoint, whose repo is then the target."""
        match = _ENDPOINT_RE.search(self.endpoint or "")
        if not match or not self.carries or (self.method or "POST") not in _WRITE_METHODS:
            return False
        if not _PLACEHOLDER_RE.match(match.group(1)):
            self.post.slug = slug_of(match.group(1))
            self.post.slug_unknown = self.post.slug is None
        return True


def _add_whole_command(post: Post, cmd: str, syntax: str, names: Dict[str, str]) -> None:
    """Judge an opaque post by all of `cmd`, plus every file the command prints (`$(cat body.md)`)."""
    post.texts.append(cmd)
    for match in _PRINTED_FILE_RE.finditer(syntax):
        raw, runtime = _literal(match.group(1), names)
        path = None if runtime else _resolve(raw, post.cwd)
        if path is not None:
            post.files.append(path)


def find_posts(cmd: str, base: Path) -> List[Post]:
    """Every `gh` write in `cmd` that carries a title or a body."""
    joined = _CONTINUATION_RE.sub(" ", cmd)
    syntax = _lib.strip_heredoc_bodies(_PS_HERESTRING_RE.sub('"$(here-string)"', joined))
    posts: List[Post] = []
    matches = list(_POST_RE.finditer(syntax))
    for n, match in enumerate(matches):
        before = syntax[:match.start()]
        names = _assignments(before)
        post = Post(_cwd_at(before, base, names))
        span = syntax[match.end():matches[n + 1].start() if n + 1 < len(matches) else len(syntax)]
        reader = _Reader(post, names, bool(match.group("api")))
        if names.get("gh_repo"):
            post.slug = slug_of(names["gh_repo"])
        reader.read(_call_words(match.group("globals")) + _call_words(span))
        if reader.api:
            if not reader.is_api_write():
                continue
        elif not reader.carries:
            # Flags the word split missed (escaped quotes in a nested shell) still mean a body.
            if not _BODY_FLAG_RE.search(span):
                continue
            post.opaque = True
        # A command that names its own body file twice may be writing it, so the file on disk is not yet the body.
        if any(syntax.count(path.name) > 1 or not path.is_file() for path in post.files):
            post.opaque = True
        if post.opaque:
            _add_whole_command(post, cmd, syntax, names)
        posts.append(post)
    return posts
