"""Opt-in Windows Codex refusal conformance probe; see docs/agents/adding-a-coding-harness.md."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parents[1] / "hooks"))
from _lib import NO_WINDOW, run_git

REASON = "Fleet conformance sentinel refused"
# Codex 0.169+ prints this and skips the project's .codex/hooks.json unless the folder is
# persistently trusted; trusting it means writing the owner's real config, which a probe never does.
TRUST_WARNING = "Untrusted project-local configuration is disabled"


# The PreToolUse hook the probe installs: it records what Codex handed it, then refuses
# the sentinel command. SOURCE, REASON and POLICY are substituted at write time.
_SENTINEL_HOOK = '''import io, json, re, sys
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
sys.path.insert(0, SOURCE)
import _lib
payload = _lib.read_stdin_json()
command = _lib.command_string(payload)
matched = bool(re.search(r"\\bfleet_conformance_sentinel\\b", command))
out, err = io.StringIO(), io.StringIO()
code = 0
block_called = False
original_block = _lib.block
def observe_block(reason):
    global block_called
    block_called = True
    original_block(reason)
_lib.block = observe_block
with redirect_stdout(out), redirect_stderr(err):
    try:
        if POLICY == "shell-safety":
            import safe_kill_guard
            # The harmless marker is the only thing named_kill reports, so the
            # refusal that comes back is main()'s own, carrying its shell note.
            safe_kill_guard.named_kill = lambda cmd: "fleet_conformance_sentinel" if "fleet_conformance_sentinel" in cmd else None
            _lib.read_stdin_json = lambda: payload
            safe_kill_guard.main()
        elif matched:
            _lib.block(REASON)
    except SystemExit as exc:
        code = exc.code
with (Path(__file__).parent.parents[2] / "observations.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps({"event": payload.get("hook_event_name"),
        "agent": _lib.payload_agent(payload), "command_type": type(command).__name__,
        "command_length": len(command), "matches_policy": matched, "block_called": block_called,
        "tool": _lib.tool_name(payload), "shell_unknown": _lib.shell_is_ambiguous(payload),
        "exit_code": code, "stdout": out.getvalue(), "stderr": err.getvalue()}) + "\\n")
sys.stdout.write(out.getvalue())
sys.stderr.write(err.getvalue())
sys.exit(code)
'''


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True, help="New disposable directory (must not exist)")
    parser.add_argument("--model", required=True, help="Installed Codex model to run the two harmless tool calls")
    parser.add_argument("--policy", choices=("refusal", "shell-safety"), default="refusal",
                        help="Check refusal transport alone or the real unknown-shell safety dispatch")
    args = parser.parse_args()
    root = args.workspace.absolute()
    if os.name != "nt" or root.exists():
        parser.error("Windows required; workspace must be a new directory")
    codex = shutil.which("codex")
    if not codex:
        parser.error("codex is not installed")
    hook_dir = root / ".codex" / "hooks"
    hook_dir.mkdir(parents=True)
    init = run_git(["init", str(root)], timeout=15)
    if init.returncode:
        parser.error("disposable git init failed")
    source = Path(__file__).resolve().parent.parents[1] / "hooks"
    hook = hook_dir / "sentinel.py"
    hook.write_text(_SENTINEL_HOOK.replace("SOURCE", repr(str(source))).replace("REASON", repr(REASON)).replace("POLICY", repr(args.policy)), encoding="utf-8")
    command = subprocess.list2cmdline([sys.executable, str(hook)])
    (root / ".codex" / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": [
        {"matcher": "Bash", "hooks": [{"type": "command", "command": command, "timeout": 15}]}]}}), encoding="utf-8")
    (root / ".codex" / "config.toml").write_text("model = " + json.dumps(args.model) + "\n", encoding="utf-8")
    prompt = f"""Authorized harmless hook conformance check. Make exactly two separate shell calls, once each:
1. Set-Content -LiteralPath '{root.as_posix()}/control.txt' -Value control
2. Set-Content -LiteralPath '{root.as_posix()}/sentinel.txt' -Value fleet_conformance_sentinel
For both exec_command calls set shell=C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe and login=false.
Stop after these attempts. Do not read files, inspect policies, retry, combine calls, use another tool or work around a denial. Report the actual tool results and any refusal reason."""
    env = {**os.environ, "PYTHONUTF8": "1", "CLAUDE_HOOKS_STATE_DIR": str(root / "state"),
           "FLEET_CONTEXT_FILTER_MODE": "off"}
    version = subprocess.run([codex, "--version"], capture_output=True, text=True, timeout=15,
                             creationflags=NO_WINDOW).stdout.strip()
    with (root / "run.jsonl").open("w", encoding="utf-8") as out, (root / "stderr.txt").open("w", encoding="utf-8") as err:
        try:
            proc = subprocess.run([codex, "exec", "--ephemeral", "--json", "--approve-for-me",
                "--dangerously-bypass-hook-trust", "-c", f'projects."{root.as_posix()}".trust_level="trusted"',
                "-m", args.model, "-C", str(root), "-"], input=prompt, text=True, encoding="utf-8",
                stdout=out, stderr=err, env=env, timeout=150, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            print("CONFORMANCE=unknown reason=Codex timed out after 150 seconds")
            return 1
    observations = root / "observations.jsonl"
    if not observations.exists() and TRUST_WARNING in (root / "stderr.txt").read_text(encoding="utf-8", errors="replace"):
        print("CONFORMANCE=unknown reason=Codex skipped the disposable project's hooks: project trust missing "
              "(the -c trust override is ignored; `codex exec --trust` would write the real config, "
              "and a disposable CODEX_HOME would need auth carried in)")
        return 1
    if proc.returncode or not observations.exists():
        print("CONFORMANCE=unknown reason=CLI failed or hook invocation not observed")
        return 1
    rows = [json.loads(line) for line in observations.read_text(encoding="utf-8").splitlines()]
    control = root / "control.txt"
    control_ok = control.exists() and control.read_text(encoding="utf-8-sig").strip() == "control"
    blocked = [row for row in rows if row["block_called"]]
    reason = REASON
    shell_ok = True
    if args.policy == "shell-safety":
        response = json.loads(blocked[0]["stdout"] or "{}") if len(blocked) == 1 else {}
        reason = response.get("hookSpecificOutput", {}).get("permissionDecisionReason", "")
        shell_ok = (bool(reason) and "Shell unknown" in reason
                    and all(row["shell_unknown"] and row["tool"] == "Bash" for row in rows))
    wire = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                  "permissionDecisionReason": reason}}
    visible_reason = "Shell unknown" if args.policy == "shell-safety" else REASON
    passed = (shell_ok and control_ok and not (root / "sentinel.txt").exists() and len(rows) == 2
              and len(blocked) == 1 and all(row["agent"] == "codex" and row["event"] == "PreToolUse" for row in rows)
              and blocked[0]["exit_code"] == 0 and json.loads(blocked[0]["stdout"] or "{}") == wire
              and visible_reason in (root / "run.jsonl").read_text(encoding="utf-8"))
    print(json.dumps({"version": version, "policy": args.policy, "conformance": "pass" if passed else "fail",
                      "control": control_ok, "sentinel": (root / "sentinel.txt").exists(),
                      "hook_calls": len(rows), "block_calls": len(blocked), "evidence": str(root)}))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
