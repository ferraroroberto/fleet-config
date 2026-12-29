"""Tests for the nightly full run of the design-review browser suite (.claude/skills/design-review-nightly/nightly.py).

The suite and `gh` are stubbed: a red run files exactly one issue under the nightly's marker kind and carries the
run's output tail; a green run closes that issue and files nothing; a run the suite called partly run, skipped or
never finished is exit 3 and touches no issue; a checkout that is not a clean main is exit 3 before the suite starts.

Run: `.venv/Scripts/python.exe tests/unit/design_review_nightly/test_nightly.py` from the repo root  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path[:0] = [str(REPO / sub) for sub in (".claude/skills/design-review-nightly", "tests/_lib", "tests", "skills/_lib")]
import nightly  # noqa: E402
from check_harness import PARTLY_EXIT, CheckHarness  # noqa: E402

_h = CheckHarness()
check = _h.check


def drive(code, output="last line", *, why=None, argv=()):
    """One nightly run with the suite stubbed: (exit code, printed text, upsert mock, close mock)."""
    out = io.StringIO()
    with mock.patch.object(nightly, "not_on_main", return_value=why), \
            mock.patch.object(nightly.git_run, "origin_slug", return_value="owner/name"), \
            mock.patch.object(nightly.audit_issue, "upsert_issue", return_value="https://example.invalid/1") as up, \
            mock.patch.object(nightly.audit_issue, "cmd_close") as close, \
            mock.patch.object(nightly.audit_issue, "dry_run_lines", return_value=["ACTION=create"]), \
            contextlib.redirect_stdout(out):
        rc = nightly.main(list(argv), runner=lambda: (code, output))
    return rc, out.getvalue(), up, close


rc, text, up, close = drive(1, "FAILED 1 check(s):\n  - LAYOUT-07 walk went wrong")
check(rc == 1 and up.call_count == 1 and not close.called, f"a red run is exit 1 and files one issue -- {rc} {up.call_count}")
repo, kind, _title, body, label = up.call_args.args
check((repo, kind, label) == ("owner/name", nightly.KIND, "bug") and "LAYOUT-07 walk went wrong" in body,
      f"the issue is the nightly's own kind, labelled bug, and carries the failing check -- {up.call_args.args[:3]}")

rc, _t, up, _c = drive(1, "FAILED again")
check(rc == 1 and up.call_args.args[1] == nightly.KIND, "a second red night goes to the same marker kind, so the managed issue is edited, not duplicated")

rc, _t, up, close = drive(0, "test_design_review_browser: all checks pass")
check(rc == 0 and not up.called and close.call_args.args[1] == nightly.KIND, f"a green run files nothing and closes the nightly's issue -- {rc}")

for name, code in (("partly run", PARTLY_EXIT), ("skipped", nightly.SKIP_EXIT), ("never finished", None)):
    rc, text, up, close = drive(code)
    check(rc == 3 and not up.called and not close.called and "not confirmed" in text, f"a {name} suite is exit 3, never a pass, and touches no issue -- {rc}")

rc, text, up, close = drive(0, why="the checkout is on a-branch, not main")
check(rc == 3 and not up.called and not close.called and "not main" in text, "a checkout that is not main is exit 3 before the suite's result is read")

rc, text, up, _c = drive(1, "FAILED", argv=["--dry-run"])
check(rc == 1 and not up.called and "ACTION=" in text, f"--dry-run on a red run prints the plan and writes nothing -- {text[-200:]}")

_h.report_and_exit("test_nightly")
