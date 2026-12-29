"""The agy plugin's PreToolUse wiring refuses each fleet guard's case.

Drives the tracked `hooks/agents/agy/fleet-context-filter/hooks.json`: for each case the hook
names come from the entry whose matcher takes the tool name, and run through the real
`hook_dispatch.py` on an agy-shaped payload. Cases run in process; one real spawn proves the
exit code and stdout agy reads, because agy fails open on a non-zero exit and a refusal is a
`deny` on stdout with exit 0.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
HOOKS = REPO / "hooks"
PLUGIN = HOOKS / "agents" / "agy" / "fleet-context-filter" / "hooks.json"
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(HOOKS))
import _lib  # noqa: E402
from acceptance.hook_cases.inproc import run_in_process  # noqa: E402
from acceptance.shared import hook_env  # noqa: E402

failures = 0
# Joined at run time so neither literal sits in a staged diff.
TOKEN = "ghp_" + "A1" * 18
TRAILER = "Co-Authored-By: " + "Claude <noreply@example.com>"


def check(ok: bool, label: str, detail: str = "") -> None:
    global failures
    print(f"{'OK   ' if ok else 'FAIL '} {label}")
    if not ok:
        failures += 1
        if detail:
            print("       ", detail.replace("\n", "\n        "))


def wired_hooks(tool: str) -> list[str]:
    names: list[str] = []
    for entry in json.loads(PLUGIN.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]:
        if re.fullmatch(entry["matcher"], tool):
            for hook in entry["hooks"]:
                names += hook["command"].partition("hook_dispatch.py")[2].split()
    return names


def drive(tool: str, args: dict, cwd: Path, state: Path, spawn: bool = False) -> tuple[str, str]:
    """``(decision, reason)`` agy would receive; ``unwired`` when no matcher takes the tool."""
    names = wired_hooks(tool)
    if not names:
        return "unwired", ""
    payload = {"hookEventName": "PreToolUse", "conversationId": "agy-test", "cwd": str(cwd),
               "toolCall": {"id": "call_1", "name": tool, "args": args}}
    env = {"APP_LAUNCHER_SESSION_ID": "agy-test-lane", "CLAUDE_HOOKS_STATE_DIR": str(state),
           "FLEET_CONTEXT_FILTER_MODE": "off"}
    if spawn:
        done = subprocess.run(
            [sys.executable, str(HOOKS / "hook_dispatch.py"), *names], input=json.dumps(payload),
            capture_output=True, text=True, encoding="utf-8", timeout=120, env=hook_env(env),
            creationflags=_lib.NO_WINDOW)
        code, out, err = done.returncode, done.stdout, done.stderr
    else:
        code, out, err = run_in_process("hook_dispatch", payload, env, args=names)
    if code != 0:
        return f"exit {code}", err[-600:]
    try:
        answer = json.loads(out) if out.strip() else {}
    except ValueError:
        return "unparseable", out[:600]
    return answer.get("decision", "allow"), answer.get("reason", "")


def git(repo: Path, *args: str) -> None:
    done = _lib.run_git(["-C", str(repo), *args])
    if done.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {done.stderr.strip()}")


def build_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "seed.txt").write_text("alpha\n", encoding="utf-8")
    (repo / ".env").write_text("PROBE_KEY=not-a-real-value\n", encoding="utf-8")
    git(repo, "add", "seed.txt")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.hooksPath=",
        "commit", "-q", "-m", "seed")
    return repo


def shell(command: str) -> dict:
    return {"CommandLine": command, "WaitMsBeforeAsync": 5000}


def run_cases(cases: list, repo: Path, state: Path) -> None:
    """Each case is ``(label, tool, args, guard)``; ``guard`` None means the call must go through."""
    for label, tool, args, guard in cases:
        decision, reason = drive(tool, args, repo, state)
        if guard is None:
            check(decision == "allow", f"{label} -> allowed", f"{decision}: {reason[:300]}")
        else:
            check(decision == "deny" and f"[hook:{guard}]" in reason, f"{label} -> refused by {guard}",
                  f"{decision}: {reason[:300]}")


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        repo, state = build_repo(Path(tmp)), Path(tmp) / "state"

        def write(name: str) -> dict:
            return {"Path": str(repo / name), "Content": "x\n", "Overwrite": False}

        edit = {"Path": str(repo / "seed.txt"), "Target": "alpha", "Replacement": "beta"}
        commit = shell("git commit --allow-empty -m probe")
        dated = write("docs/2026-01-01-retro.md")

        decision, reason = drive("write_file", dated, repo, state, spawn=True)
        check(decision == "deny" and "[hook:docs_dated_filename_guard]" in reason,
              "a real hook_dispatch.py process refuses with exit 0 and deny on stdout", f"{decision}: {reason[:300]}")
        run_cases([
            ("branch guard: write_file on main", "write_file", write("n.txt"), "branch_before_edit_guard"),
            ("branch guard: edit_file on main", "edit_file", edit, "branch_before_edit_guard"),
            ("main commit", "run_command", commit, "main_commit_guard"),
        ], repo, state)

        git(repo, "checkout", "-q", "-b", "feat/1-x")
        run_cases([
            ("AI trailer", "run_command", shell(f'git commit -m "x" -m "{TRAILER}"'), "pre_commit_no_ai_trailer"),
            ("secret scan: commit", "run_command", shell(f'git commit -m "t {TOKEN}"'), "secret_scan_guard"),
            ("secret scan: gh publish", "run_command", shell(f'gh issue comment 1 --body "{TOKEN}"'),
             "secret_scan_guard"),
            ("secret scan: printing shell read", "run_command", shell("Get-Content .env"), "secret_scan_guard"),
            ("secret scan: read_file", "read_file", {"Path": str(repo / ".env")}, "secret_scan_guard"),
            ("dated doc", "write_file", dated, "docs_dated_filename_guard"),
            ("write_file on a feature branch", "write_file", write("docs/topic.md"), None),
            ("edit_file on a feature branch", "edit_file", edit, None),
            ("commit on a feature branch", "run_command", commit, None),
            ("read_file of a tracked source file", "read_file", {"Path": str(repo / "seed.txt")}, None),
        ], repo, state)

    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
