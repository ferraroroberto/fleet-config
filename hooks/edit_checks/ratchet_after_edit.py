"""Run a repo's per-file ratchets on the files just edited, so hits are fixed while fresh.

Triggers on `PostToolUse` for native edits and Codex `apply_patch`.
**Non-blocking**: the edit already happened, so new hits come back through
`_lib.warn()` on the event's model-visible channel and the agent fixes them
now instead of at the finish gate.

A file's repo is its nearest ancestor holding a `.fleet.toml`. That repo opts in
by carrying the scaffold's runner (`scripts/run_ratchets.py`, or
`scripts/ratchets/run_ratchets.py` where the scaffold files it) with its
`--files` mode. A repo without one, a runner without `--files`, or a project
set `per_file_ratchets = false` in `hooks/projects.toml` is not applicable and
stays silent. A run that cannot answer (exit 2/3, no `PER_FILE=` line, a
timeout, an interpreter that will not start) is its own `unverified` nudge,
never folded into a pass.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _lib

logger = logging.getLogger(__name__)

RUNNER_PATHS = (Path("scripts") / "run_ratchets.py", Path("scripts") / "ratchets" / "run_ratchets.py")
# The runner answers a typical file in under a second; 10 s leaves room for a
# loaded box without stalling the edit loop. Tests shorten it through the env.
TIMEOUT_S = float(os.environ.get("CLAUDE_HOOKS_RATCHET_TIMEOUT_S", "10"))
# A nudge long enough to act on, short enough not to flood the context.
MAX_HIT_LINES = 20


def repo_root(target: Path) -> Path | None:
    """The nearest ancestor of `target` holding a `.fleet.toml`, or None."""
    for parent in target.parents:
        if (parent / ".fleet.toml").is_file():
            return parent
    return None


def per_file_runner(root: Path) -> Path | None:
    """The repo's ratchet runner when it has the `--files` mode, else None."""
    for rel in RUNNER_PATHS:
        runner = root / rel
        if not runner.is_file():
            continue
        try:
            text = runner.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        return runner if '"--files"' in text else None
    return None


def opted_out(root: Path) -> bool:
    project = _lib.detect_project(root)
    return project is not None and project.extra.get("per_file_ratchets") is False


def run_runner(root: Path, runner: Path, files: list[Path]) -> tuple[str, list[str]]:
    """(`pass` | `fail` | `unknown`, the lines to show) for one repo's files."""
    interpreter = _lib.find_venv_python(root)
    command = str(interpreter) if interpreter else _lib.find_python_executable()
    if not command:
        return "unknown", ["no Python interpreter found"]
    env = dict(os.environ, PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    try:
        result = subprocess.run([command, str(runner), "--files", *map(str, files)], check=False,
                                cwd=root, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=TIMEOUT_S, env=env,
                                creationflags=_lib.NO_WINDOW)
    except subprocess.TimeoutExpired:
        return "unknown", [f"timed out after {TIMEOUT_S:g} s"]
    except OSError as exc:
        return "unknown", [f"runner could not start ({exc})"]
    lines = [line.rstrip() for line in (result.stdout or "").splitlines() if line.strip()]
    state = next((line.split("=", 1)[1].strip() for line in reversed(lines)
                  if line.startswith("PER_FILE=")), None)
    body = [line for line in lines if not line.startswith("PER_FILE=")]
    logger.info("per-file ratchets root=%s files=%d exit=%s state=%s",
                root, len(files), result.returncode, state)
    if result.returncode == 0 and state == "pass":
        return "pass", []
    if result.returncode == 1 and state == "fail":
        return "fail", body
    detail = body or [line for line in (result.stderr or "").splitlines() if line.strip()][-3:]
    return "unknown", [f"exit {result.returncode}, PER_FILE={state or 'missing'}", *detail]


def main() -> None:
    payload = _lib.read_stdin_json()
    edit = _lib.edit_event(payload)
    # An unreadable patch or outcome is already reported as unverified by
    # py_syntax_check on the same event; with no known target there is no repo
    # to say a ratchet even applies to.
    if edit.status != "known" or edit.outcome != "success":
        logger.info("per-file ratchets skipped status=%s outcome=%s", edit.status, edit.outcome)
        _lib.allow()

    # The final state of each path, as py_syntax_check keeps it.
    targets: dict[Path, None] = {}
    for change in edit.targets:
        if change.source_path is not None:
            targets.pop(change.source_path, None)
        if change.operation == "delete":
            targets.pop(change.path, None)
        else:
            targets[change.path] = None

    by_repo: dict[Path, list[Path]] = {}
    for target in targets:
        root = repo_root(target) if target.is_file() else None
        if root is not None:
            by_repo.setdefault(root, []).append(target)

    notes: list[str] = []
    for root, files in by_repo.items():
        runner = per_file_runner(root)
        if runner is None or opted_out(root):
            logger.info("per-file ratchets not applicable root=%s", root)
            continue
        state, lines = run_runner(root, runner, files)
        if state == "pass":
            continue
        shown = lines[:MAX_HIT_LINES]
        if len(lines) > len(shown):
            shown.append(f"+{len(lines) - len(shown)} more")
        if state == "fail":
            notes.append(f"ratchets: new hits in {root.name}; fix them now, while the edit is fresh:\n"
                         + "\n".join(shown))
        else:
            notes.append(f"ratchets: unverified in {root.name} - the per-file run could not answer:\n"
                         + "\n".join(shown))
    if notes:
        _lib.warn("\n".join(notes))
    _lib.allow()


if __name__ == "__main__":
    main()
