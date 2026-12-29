"""Shared preamble of the chief_ops suites: import paths, the harness and the board-card fixture.

Imported first by every `test_*.py` here (the script's own folder is on `sys.path`). No
network, no `gh`, no live launcher: every part drives synthetic board payloads.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
from throwaway_dir import throwaway_dir  # noqa: E402

# `inbox` asks the launcher about the chief only when it runs inside a launcher session; a suite
# started from one must not reach the live launcher.
os.environ.pop("APP_LAUNCHER_SESSION_ID", None)
# `board` appends a `grokbot=` reading; point it at nothing so no suite reads the real app's files.
os.environ["GROKBOT_EXE"] = os.devnull
os.environ["GROKBOT_STATUS_FILE"] = os.devnull
# Every dispatch writes its repo hold to the hooks-state dir: each suite starts on a throwaway one,
# never an inherited one (the live chief's, or the gate's own leak-checked folder).
_DEFAULT_STATE_DIR = str(throwaway_dir("chief_ops_suite_state_"))
os.environ["CLAUDE_HOOKS_STATE_DIR"] = _DEFAULT_STATE_DIR

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
import chief_ops as co  # noqa: E402
from chief import folder_trust  # noqa: E402
from chief import steer_delivery as sd  # noqa: E402
from chief.plan_groups import facts  # noqa: E402

# Every plan write reads live issue state. A suite reads none unless it says so, which is `unknown`.
facts.read_issues = lambda refs, parents: {}
facts.read_machines = lambda: None


class InstantClock:
    """A monotonic clock that a sleep moves forward, so a dispatch's wait for the Board listing ends
    at once in a suite whose fake Board never lists the new lane."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps = 0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps += 1
        self.now += seconds


_LISTING_CLOCK = InstantClock()
co.dispatch._wait_clock, co.dispatch._wait_sleep = _LISTING_CLOCK.monotonic, _LISTING_CLOCK.sleep

# Every dispatch and drain check here runs against fake repo names and no Claude config; the
# folder-trust preflight is driven for real only by test_folder_trust.py, through this saved original.
REAL_FOLDER_TRUST_CHECK = folder_trust.check
folder_trust.check = lambda repo, model=None: (folder_trust.TRUSTED, "")

sys.path.insert(0, str(REPO / "hooks"))
import notify_on_idle  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import make_upstream_and_clone, run_git  # noqa: E402

_h = CheckHarness()
check = _h.check


def _session_card(**over):
    base = {
        "session_id": "abc12345-0000",
        "agent": "claude",
        "label": "",
        "project": "app-launcher",
        "status": "working",
        "age_seconds": 120,
        "alive": True,
        "kind": "pty",
    }
    base.update(over)
    return base


_OPEN = "## Findings\n\n- [ ] an open finding\n- [x] a fixed one"
def _issue(repo, number, kind="design-drift", labels=(), title="findings", findings=_OPEN):
    body = f"<!-- audit-managed: kind={kind} -->\n\n{findings}" if kind else "plain issue"
    return {"number": number, "title": title, "body": body,
            "labels": [{"name": name} for name in labels], "repository": {"name": repo}}


def _red(repo, number, labels=(), body="Main's nightly gate is red.\n\nLatest failing run: 123."):
    return {"number": number, "title": "main's nightly gate is red", "body": body,
            "labels": [{"name": name} for name in ("ci-red-main", *labels)], "repository": {"name": repo}}


_CHIEF_SID = "7abf17b1b8134042b628557617a5414e"


_WORKER_SID = "27c7aace60ce4d2ba40e2e0f19dd8ca5"


_exchange_columns = {
    "claude_turn": [
        _session_card(project="life-os", session_id="d235f290aaaaaaaaaaaaaaaaaaaaaaaa"),
        _session_card(project="minecraft-bedrock-bot", session_id="d235f299bbbbbbbbbbbbbbbbbbbbbbbb"),
    ],
    "your_turn": [_session_card(project="local-llm-hub", session_id="ad3e8bbbcccccccccccccccccccccccc")],
    "other": [],
}


__all__ = ['REAL_FOLDER_TRUST_CHECK', 'REPO', '_CHIEF_SID', '_OPEN', '_WORKER_SID', '_exchange_columns', '_h', '_issue', '_red', '_session_card', 'check', 'co', 'make_upstream_and_clone', 'notify_on_idle', 'run_git', 'sd']
