"""Acceptance checks for `hooks/edit_checks/ratchet_after_edit.py`.

Each case builds a throwaway repo (a `.fleet.toml` plus a stub
`run_ratchets.py`) and drives the real hook as a subprocess with a real
`PostToolUse` payload. The stubs answer the runner's `--files` contract
(`file:line rule message` lines, then `PER_FILE=<state>`, exit 0/1/3), so these
prove the hook's reading of that contract without depending on another repo's
checkout. The nudge must ride `hookSpecificOutput.additionalContext`, the
channel the model reads on this event.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from acceptance.shared import _Checker, run

HIT = "src/app.py:3 structure:function-length build() is 140 lines (limit 100)"

STUBS = {
    "fail": f'import sys\nprint("{HIT}")\nprint("PER_FILE=fail")\nsys.exit(1)\n',
    "pass": 'print("PER_FILE=pass")\n',
    "unknown": 'import sys\nprint("structure: baseline unreadable")\nprint("PER_FILE=unknown")\nsys.exit(3)\n',
    "slow": 'import time\ntime.sleep(20)\nprint("PER_FILE=pass")\n',
    "silent_crash": 'import sys\nsys.exit(0)\n',
}


def _repo(base: Path, name: str, stub: str | None, *, files_mode: bool = True,
          nested: bool = False) -> Path:
    """A repo holding `src/app.py`, optionally a runner stub; returns the edited file."""
    root = base / name
    (root / "src").mkdir(parents=True)
    (root / ".fleet.toml").write_text('layer = "enabling"\n', encoding="utf-8")
    if stub is not None:
        runner = root / "scripts" / ("ratchets" if nested else "") / "run_ratchets.py"
        runner.parent.mkdir(parents=True, exist_ok=True)
        # The hook detects the per-file mode by the argparse flag's literal.
        mode = '# parser.add_argument("--files", nargs="+")\n' if files_mode else ""
        runner.write_text(mode + STUBS[stub], encoding="utf-8")
    target = root / "src" / "app.py"
    target.write_text("def build():\n    return 1\n", encoding="utf-8")
    return target


def _drive(target: Path, extra_env: dict[str, str] | None = None) -> tuple[int, str]:
    env = {"CLAUDE_HOOKS_RATCHET_TIMEOUT_S": "3", **(extra_env or {})}
    code, out, _err = run("edit_checks/ratchet_after_edit", {
        "hook_event_name": "PostToolUse", "tool_name": "Edit",
        "tool_input": {"file_path": str(target)},
    }, extra_env=env)
    return code, out


def _context(out: str) -> str:
    try:
        payload = json.loads(out)
    except json.JSONDecodeError:
        return ""
    hso = payload.get("hookSpecificOutput", {}) if isinstance(payload, dict) else {}
    return str(hso.get("additionalContext", "")) if hso.get("hookEventName") == "PostToolUse" else ""


def _ratchet_after_edit_unit_checks() -> tuple[int, int]:
    check = _Checker()
    tmp = Path(tempfile.mkdtemp(prefix="ratchet_after_edit_"))
    try:
        code, out = _drive(_repo(tmp, "fail", "fail"))
        check("ratchet_after_edit: a new over-limit hit -> nudge on additionalContext, exit 0",
              code == 0 and HIT in _context(out) and "new hits" in _context(out))

        code, out = _drive(_repo(tmp, "nested", "fail", nested=True))
        check("ratchet_after_edit: the scaffold's scripts/ratchets/ runner is found too",
              code == 0 and HIT in _context(out))

        code, out = _drive(_repo(tmp, "pass", "pass"))
        check("ratchet_after_edit: a clean file -> no output", code == 0 and not out.strip())

        code, out = _drive(_repo(tmp, "unknown", "unknown"))
        check("ratchet_after_edit: a runner that cannot answer -> its own unverified nudge",
              code == 0 and "unverified" in _context(out) and "baseline unreadable" in _context(out))

        code, out = _drive(_repo(tmp, "crash", "silent_crash"))
        check("ratchet_after_edit: exit 0 with no PER_FILE line is unverified, not a pass",
              code == 0 and "PER_FILE=missing" in _context(out))

        code, out = _drive(_repo(tmp, "slow", "slow"), {"CLAUDE_HOOKS_RATCHET_TIMEOUT_S": "1"})
        check("ratchet_after_edit: a runner past the timeout -> unverified nudge naming it",
              code == 0 and "timed out" in _context(out))

        code, out = _drive(_repo(tmp, "norunner", None))
        check("ratchet_after_edit: a repo without a runner -> silent", code == 0 and not out.strip())

        code, out = _drive(_repo(tmp, "oldrunner", "fail", files_mode=False))
        check("ratchet_after_edit: a runner without --files -> silent (not adopted)",
              code == 0 and not out.strip())

        loose = tmp / "loose.py"
        loose.write_text("x = 1\n", encoding="utf-8")
        code, out = _drive(loose)
        check("ratchet_after_edit: a file outside any .fleet.toml repo -> silent",
              code == 0 and not out.strip())

        opted = _repo(tmp, "optedout", "fail")
        toml = tmp / "projects.toml"
        toml.write_text(f'[optedout]\ncwd_prefix = "{opted.parents[1].as_posix()}"\n'
                        "per_file_ratchets = false\n", encoding="utf-8")
        code, out = _drive(opted, {"CLAUDE_HOOKS_PROJECTS_TOML": str(toml)})
        check("ratchet_after_edit: per_file_ratchets = false in projects.toml -> silent",
              code == 0 and not out.strip())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return check.failures, check.total
