"""`chief_ops.py <argv>` run in this process, for the suites that drive its CLI many times.

Same parser, exit codes and output as the spawned command, with no process start and no `gh`: every
issue state reads as unknown. A suite that needs the real entry point spawns it once itself.
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "_lib"))
import chief_ops  # noqa: E402
from chief.plan_groups import facts  # noqa: E402


def run(*argv: str, state_dir: Path) -> subprocess.CompletedProcess:
    """The command's exit code, stdout and stderr, with its state files under `state_dir`."""
    out, err = io.StringIO(), io.StringIO()
    with (mock.patch.dict(os.environ, {"CLAUDE_HOOKS_STATE_DIR": str(state_dir)}),
          mock.patch.object(facts, "read_issues", lambda refs, parents: {}),
          contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
        try:
            code = chief_ops.main(list(argv))
        except SystemExit as exc:  # argparse refuses a bad argument this way
            code = exc.code
    return subprocess.CompletedProcess(argv, code, out.getvalue(), err.getvalue())
