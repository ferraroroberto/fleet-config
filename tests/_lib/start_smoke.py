"""The clean-tree ratchet's start smoke: run the shell hooks once, as a harness starts them.

Run by `fleet_ratchets.clean_tree_ratchet` (`[clean_tree_ratchet]` in `.fleet.toml`), which sets
`CLAUDE_HOOKS_STATE_DIR` to a scratch folder. The home folder moves there too, so no hook reads or
writes live state. The payload's command is only inspected by the guards, never executed. Exits
non-zero when the scratch folder is missing or a hook cannot answer.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from no_window import NO_WINDOW  # noqa: E402

STATE_ENV = "CLAUDE_HOOKS_STATE_DIR"
# The shell guards `settings.template.json` wires on PreToolUse: none reaches a service.
HOOKS = (
    "pre_commit_no_ai_trailer", "main_commit_guard", "gh_body_file_guard", "bash_cmdexe_syntax_guard",
    "bash_windows_path_guard", "secret_scan_guard", "safe_kill_guard", "venv_discipline",
    "ui_proof_merge_guard", "context_filter_hook",
)


def main() -> int:
    scratch = os.environ.get(STATE_ENV)
    if not scratch:
        print(f"start_smoke: {STATE_ENV} is not set, so the hooks would use live state", file=sys.stderr)
        return 2
    env = {k: v for k, v in os.environ.items() if not k.startswith(("APP_LAUNCHER_", "CLAUDE_CODE_"))}
    env.update(HOME=scratch, USERPROFILE=scratch)
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "session_id": "start-smoke",
               "cwd": str(REPO), "tool_input": {"command": "git status"}}
    done = subprocess.run(
        [sys.executable, str(REPO / "hooks" / "hook_dispatch.py"), *HOOKS],
        input=json.dumps(payload).encode("utf-8"), cwd=REPO, env=env, capture_output=True,
        creationflags=NO_WINDOW, timeout=45, check=False,
    )
    sys.stderr.write(done.stderr.decode("utf-8", "replace"))
    return done.returncode


if __name__ == "__main__":
    raise SystemExit(main())
