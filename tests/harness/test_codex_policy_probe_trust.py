"""The Codex policy probe reports untrusted project folders as unknown, never pass or fail."""

# test-value-exempt: tests the probe script under tests/harness/, so unit "codex_policy_probe_trust" adds no source line of its own

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import probe_codex_policies as probe  # noqa: E402

_TRUST_STDERR = "warning: Untrusted project-local configuration is disabled. Run `codex exec --trust`."


class SkippedProjectHookTests(unittest.TestCase):
    def test_warning_without_observation_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stderr-feature.txt").write_text(_TRUST_STDERR, encoding="utf-8")
            self.assertTrue(probe.project_hooks_skipped_untrusted(root, "feature"))

    def test_observation_means_hooks_ran_despite_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stderr-feature.txt").write_text(_TRUST_STDERR, encoding="utf-8")
            (root / "hook-observations.jsonl").write_text("{}\n", encoding="utf-8")
            self.assertFalse(probe.project_hooks_skipped_untrusted(root, "feature"))

    def test_no_warning_is_not_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stderr-feature.txt").write_text("", encoding="utf-8")
            self.assertFalse(probe.project_hooks_skipped_untrusted(root, "feature"))

    def test_missing_stderr_file_is_not_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(probe.project_hooks_skipped_untrusted(Path(tmp), "feature"))


@unittest.skipUnless(os.name == "nt", "the probe is Windows-only")
class UntrustedWorkspaceTests(unittest.TestCase):
    def test_trust_warning_everywhere_is_unknown_and_exits_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "ws"
            # A stand-in for `codex` that prints the trust warning and runs no hook.
            stub = Path(tmp) / "codex.cmd"
            stub.write_text(
                "@echo off\r\nif \"%1\"==\"--version\" (echo codex-cli 0.0.0& exit /b 0)\r\n"
                f"echo {_TRUST_STDERR} 1>&2\r\nexit /b 0\r\n", encoding="utf-8")
            out = io.StringIO()
            with (mock.patch.object(sys, "argv", ["probe", "--workspace", str(workspace), "--model", "m"]),
                  mock.patch.object(probe.shutil, "which", return_value=str(stub)),
                  mock.patch.object(probe, "run_git", return_value=mock.Mock(returncode=0)),
                  contextlib.redirect_stdout(out)):
                code = probe.main()
            report = json.loads(out.getvalue())
            self.assertEqual(code, 1)
            self.assertEqual(report["conformance"], "unknown")
            self.assertIn("project trust missing", report["reason"])
            self.assertEqual(report["untrusted_legs"], ["feature", "main", "project-hook-discovery"])


if __name__ == "__main__":
    unittest.main()
