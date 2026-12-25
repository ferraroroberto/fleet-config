"""Antigravity (`agy`) status line, its per-session context snapshot, and the opt-in config merge.

`agy` pipes a JSON payload to a ``type = "command"`` `statusLine` on stdin and
shows the first line the command prints (payload fields and the version they
were probed on: ``docs/agents/cross-agent-parity.md``). Rendered here in the Claude
status line's shape, usage first so it survives a narrow pane::

    12%c | Orchestrator (Neon) | app-launcher (main)

Every render also writes ``session-context/<conversation_id>.json`` in the
shape ``docs/chief/lane-compact.md`` defines, so the lane handoff-then-compact hold
can read an `agy` lane's context the way it reads a Claude lane's. `agy`'s
``session_id`` is its conversation id, the same value its hook payloads call
``conversationId``, so the file name is the key the Stop hook looks up. The
snapshot is advisory: a write that fails never reaches the status line.

``--apply`` adds a command-type ``statusLine`` to `agy`'s ``settings.json``
only when the file has none; a row the user already set is left as it is.
``--check`` reports what ``--apply`` would do. ``install.ps1`` runs ``--check``
on every install and ``--apply`` for ``-ConfigureAgyStatusline``.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "skills" / "_lib"))
from fleet_core import runtime_files  # noqa: E402
from fleet_core.hooks_state import atomic_write_text, state_dir  # noqa: E402

from config_edit import atomic_write  # noqa: E402

logger = logging.getLogger("agy_statusline")

ESC = "\x1b"
# `agy` reports the percentage against its own auto-compaction ceiling, so 100
# is the compaction line. Red fires 15 points before it and yellow 20, the
# margins the Claude status line uses against its ceiling.
RED_AT = 85
YELLOW_AT = 80
SNAPSHOT_DIRNAME = "session-context"
# Sessions end without telling the status line, so snapshots expire by age.
SNAPSHOT_MAX_AGE_S = 3 * 24 * 3600
# `agy` writes the id empty before the first turn; a real one is a UUID.
_SESSION_ID_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")


class ConfigError(ValueError):
    """Raised when agy's settings cannot be safely updated."""


def _colored(text: str, color: Optional[str]) -> str:
    return f"{ESC}[{color}m{text}{ESC}[0m" if color else text


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _window(payload: dict) -> dict:
    window = payload.get("context_window")
    return window if isinstance(window, dict) else {}


def _used_percentage(payload: dict) -> Optional[float]:
    """The context percentage, or None while `agy` has not learned the window size.

    `agy` sends ``0`` for the percentage and ``0`` for the window size before
    its first model catalogue read; that zero is "unknown", not "empty".
    """
    window = _window(payload)
    if not _number(window.get("context_window_size")):
        return None
    return _number(window.get("used_percentage"))


def _context(payload: dict) -> str:
    used = _used_percentage(payload)
    if used is None:
        return ""
    pct = round(used)
    color = "31" if pct >= RED_AT else "33" if pct >= YELLOW_AT else "32"
    return _colored(f"{pct}%c", color)


def _model(payload: dict) -> str:
    model = payload.get("model")
    return str(model.get("display_name") or model.get("id") or "") if isinstance(model, dict) else ""


def _git_dir(folder: Path) -> Optional[Path]:
    """The git directory of the checkout holding `folder`, following a worktree's `.git` file."""
    # A relative folder would climb into the status line process's own checkout.
    if not folder.is_absolute():
        return None
    for candidate in (folder, *folder.parents):
        dot_git = candidate / ".git"
        if dot_git.is_dir():
            return dot_git
        if dot_git.is_file():
            try:
                text = dot_git.read_text(encoding="utf-8").strip()
            except OSError:
                return None
            if text.startswith("gitdir:"):
                target = Path(text[len("gitdir:"):].strip())
                return target if target.is_absolute() else (candidate / target)
            return None
    return None


def _branch(folder: str) -> str:
    """The checked-out branch read from HEAD, with no `git` spawn per render."""
    git_dir = _git_dir(Path(folder)) if folder else None
    if git_dir is None:
        return ""
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    prefix = "ref: refs/heads/"
    return head[len(prefix):] if head.startswith(prefix) else ""


def _place(payload: dict) -> str:
    workspace = payload.get("workspace") if isinstance(payload.get("workspace"), dict) else {}
    folder = workspace.get("current_dir") or payload.get("cwd") or ""
    name = Path(folder).name if folder else ""
    branch = _branch(folder)
    return f"{name} ({branch})" if name and branch else name


def render(payload: dict) -> str:
    """The one status row for `payload`; a segment `agy` did not report is left out."""
    segments = (_context(payload), _model(payload), _place(payload))
    return " | ".join(segment for segment in segments if segment)


def session_id(payload: dict) -> Optional[str]:
    """The conversation id, or None before the first turn (and for anything not shaped like one)."""
    value = payload.get("session_id") or payload.get("conversation_id")
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or not set(value) <= _SESSION_ID_CHARS:
        return None
    return value


def write_snapshot(payload: dict, directory: Optional[Path] = None, now: Optional[float] = None) -> Optional[Path]:
    """Write this session's context snapshot; the path, or None when the payload has no session yet.

    `used_percentage` is null while the window size is unknown, which the
    reader treats as "not reported" rather than as an empty context.
    """
    sid = session_id(payload)
    if sid is None:
        return None
    clock = time.time() if now is None else now
    target_dir = directory if directory is not None else state_dir() / SNAPSHOT_DIRNAME
    runtime_files.make_dirs(target_dir, parents=True, exist_ok=True)
    model = payload.get("model") if isinstance(payload.get("model"), dict) else {}
    window = _number(_window(payload).get("context_window_size"))
    snapshot = {
        "session_id": sid,
        "harness": "antigravity",
        "used_percentage": _used_percentage(payload),
        "context_window_size": int(window) if window else None,
        "model_id": model.get("id") or None,
        "captured_at": datetime.fromtimestamp(clock, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    path = target_dir / f"{sid}.json"
    # A reader can hold the file open on Windows; a few short retries ride that out.
    atomic_write_text(path, json.dumps(snapshot, indent=2), newline="\n", replace_retries=3)
    _expire_old(target_dir, clock, keep=path)
    return path


def _expire_old(directory: Path, clock: float, keep: Path) -> None:
    for entry in directory.glob("*.json"):
        try:
            if entry != keep and clock - entry.stat().st_mtime > SNAPSHOT_MAX_AGE_S:
                entry.unlink()
        except OSError:
            continue


def status_line_command() -> str:
    """This script under this interpreter, as `agy`'s command line."""
    command = f"{Path(sys.executable).as_posix()} {Path(__file__).resolve().as_posix()}"
    # `agy` runs the command through `cmd /c`, which strips the outer quotes of a
    # command that is quoted twice, so a path with a space cannot be quoted safely.
    if command.count(" ") != 1:
        raise ConfigError("the interpreter and script paths must not contain spaces")
    return command


def merge_status_line(text: str, command: str) -> tuple[str, str]:
    """`text` with a command-type `statusLine`, and what happened.

    ``added`` sets one key; ``unchanged`` means this exact row is already set;
    ``kept-user-row`` means another row is set and is left alone.
    """
    try:
        settings = json.loads(text) if text.strip() else {}
    except ValueError as exc:
        raise ConfigError(f"settings.json is not valid JSON: {exc}") from exc
    if not isinstance(settings, dict):
        raise ConfigError("settings.json is not an object")
    existing = settings.get("statusLine")
    if existing is not None:
        same = isinstance(existing, dict) and existing.get("type") == "command" and existing.get("command") == command
        return text, "unchanged" if same else "kept-user-row"
    settings["statusLine"] = {"type": "command", "command": command}
    newline = "\r\n" if "\r\n" in text else "\n"
    updated = json.dumps(settings, indent=2, ensure_ascii=False).replace("\n", newline)
    return (updated + newline if text.endswith(("\n", "\r")) else updated), "added"


def default_agy_settings_path() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli" / "settings.json"


def _read(path: Path) -> str:
    if not path.exists():
        return ""
    with path.open("r", encoding="utf-8", newline="") as handle:
        return handle.read()


def _configure(args: argparse.Namespace) -> int:
    # No agy settings folder means agy was never run here: there is nothing to wire.
    if not args.config.parent.is_dir():
        print(f"AGY_STATUSLINE status=agy-not-installed path={args.config}")
        return 0
    try:
        original = _read(args.config)
        updated, state = merge_status_line(original, status_line_command())
        if state == "added" and args.check:
            state = "update-needed"
        elif state == "added":
            atomic_write(args.config, updated)
    except (OSError, ConfigError) as exc:
        print(f"AGY_STATUSLINE status=error detail={exc}")
        return 1
    print(f"AGY_STATUSLINE status={state} path={args.config}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--apply", action="store_true", help="add the row to agy's settings.json")
    actions.add_argument("--check", action="store_true", help="report whether --apply would change it")
    parser.add_argument("--config", type=Path, default=default_agy_settings_path(), help="agy settings.json path")
    args = parser.parse_args()
    if args.apply or args.check:
        return _configure(args)
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        payload = {}
    payload = payload if isinstance(payload, dict) else {}
    try:
        write_snapshot(payload)
    except Exception:  # noqa: BLE001 -- advisory: a snapshot failure must never blank the status line
        logger.warning("agy_statusline: context snapshot not written", exc_info=True)
    print(render(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
