"""The agy plugin's PreToolUse wiring refuses each fleet guard's case.

Drives the tracked `hooks/agents/agy/fleet-context-filter/hooks.json`: for each case the hook
names come from the entry whose matcher takes the tool name, and run through the real
`hook_dispatch.py` on an agy-shaped payload. agy fails open on a non-zero exit, so a refusal
is a `deny` on stdout with exit 0.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
HOOKS = REPO / "hooks"
PLUGIN = HOOKS / "agents" / "agy" / "fleet-context-filter" / "hooks.json"
sys.path.insert(0, str(HOOKS))
import _lib  # noqa: E402

failures = 0
# Joined at run time so neither literal sits in a staged diff.
TOKEN = "ghp_" + "A1" * 18
TRAILER = "Co-Authored-By: " + "Claude <noreply@anthropic.com>"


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


def drive(tool: str, args: dict, cwd: Path, state: Path) -> tuple[str, str]:
    """``(decision, reason)`` agy would receive; ``unwired`` when no matcher takes the tool."""
    names = wired_hooks(tool)
    if not names:
        return "unwired", ""
    payload = {"hookEventName": "PreToolUse", "conversationId": "agy-test", "cwd": str(cwd),
               "toolCall": {"id": "call_1", "name": tool, "args": args}}
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_HOOKS_ALLOW_")}
    env.update({"APP_LAUNCHER_SESSION_ID": "agy-test-lane", "CLAUDE_HOOKS_STATE_DIR": str(state),
                "FLEET_CONTEXT_FILTER_MODE": "off"})
    done = subprocess.run(
        [sys.executable, str(HOOKS / "hook_dispatch.py"), *names], input=json.dumps(payload),
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=env, creationflags=_lib.NO_WINDOW)
    if done.returncode != 0:
        return f"exit {done.returncode}", done.stderr[-600:]
    try:
        answer = json.loads(done.stdout) if done.stdout.strip() else {}
    except ValueError:
        return "unparseable", done.stdout[:600]
    return answer.get("decision", "allow"), answer.get("reason", "")


def git(repo: Path, *args: str) -> None:
    done = _lib.run_git(["-C", str(repo), *args])
    if done.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {done.stderr.strip()}")


def build_repo(root: Path, branch: str) -> Path:
    repo = root / branch.replace("/", "-")
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "seed.txt").write_text("alpha\n", encoding="utf-8")
    (repo / ".env").write_text("PROBE_KEY=not-a-real-value\n", encoding="utf-8")
    git(repo, "add", "seed.txt")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.hooksPath=",
        "commit", "-q", "-m", "seed")
    if branch != "main":
        git(repo, "checkout", "-q", "-b", branch)
    return repo


def shell(command: str) -> dict:
    return {"CommandLine": command, "WaitMsBeforeAsync": 5000}


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root, state = Path(tmp), Path(tmp) / "state"
        on_main, feature = build_repo(root, "main"), build_repo(root, "feat/1-x")

        def write(repo: Path, name: str) -> dict:
            return {"Path": str(repo / name), "Content": "x\n", "Overwrite": False}

        def edit(repo: Path) -> dict:
            return {"Path": str(repo / "seed.txt"), "Target": "alpha", "Replacement": "beta"}

        refused = [
            ("branch guard: write_file on main", "write_file", write(on_main, "n.txt"), on_main,
             "branch_before_edit_guard"),
            ("branch guard: edit_file on main", "edit_file", edit(on_main), on_main, "branch_before_edit_guard"),
            ("main commit", "run_command", shell("git commit --allow-empty -m probe"), on_main,
             "main_commit_guard"),
            ("AI trailer", "run_command", shell(f'git commit -m "x" -m "{TRAILER}"'), feature,
             "pre_commit_no_ai_trailer"),
            ("secret scan: commit", "run_command", shell(f'git commit -m "t {TOKEN}"'), feature,
             "secret_scan_guard"),
            ("secret scan: gh publish", "run_command", shell(f'gh issue comment 1 --body "{TOKEN}"'), feature,
             "secret_scan_guard"),
            ("secret scan: printing shell read", "run_command", shell("Get-Content .env"), feature,
             "secret_scan_guard"),
            ("secret scan: read_file", "read_file", {"Path": str(feature / ".env")}, feature, "secret_scan_guard"),
            ("dated doc", "write_file", write(feature, "docs/2026-01-01-retro.md"), feature,
             "docs_dated_filename_guard"),
        ]
        for label, tool, args, cwd, guard in refused:
            decision, reason = drive(tool, args, cwd, state)
            check(decision == "deny" and f"[hook:{guard}]" in reason, f"{label} -> refused by {guard}",
                  f"{decision}: {reason[:300]}")

        allowed = [
            ("write_file on a feature branch", "write_file", write(feature, "docs/topic.md"), feature),
            ("edit_file on a feature branch", "edit_file", edit(feature), feature),
            ("commit on a feature branch", "run_command", shell("git commit --allow-empty -m probe"), feature),
            ("read_file of a tracked source file", "read_file", {"Path": str(feature / "seed.txt")}, feature),
        ]
        for label, tool, args, cwd in allowed:
            decision, reason = drive(tool, args, cwd, state)
            check(decision == "allow", f"{label} -> allowed", f"{decision}: {reason[:300]}")

    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
