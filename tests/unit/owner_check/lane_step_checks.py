"""Checks that a config edit or a screen check never reaches the owner, run by `test_owner_check.py`.

Both are the lane's own work: it edits its repo's machine-local config and proves a
screen with Playwright and its visual proof. A third party's account, or a real
side effect outside the machine, still reaches him.
"""

from __future__ import annotations

from typing import Callable

from owner_check import rule

_CONFIG_GAP = "add rows to the live gitignored config, then open Settings > Documents and see both"
_SCREEN_GAP = "open Settings > Documents and see both documents"

# criterion -> words its refusal must carry
_LANE_STEPS = (
    (_CONFIG_GAP, "lane's own step"),
    ("the live gitignored config/webapp_config.json gets the section fields and the two new entries by hand, "
     "then Settings > Documents > Start here opens both", "lane's own step"),
    ("the new entry is added to webapp_config.json", "lane's own step"),
    ("the machine-local hooks/projects.toml gets the new project", "lane's own step"),
    (_SCREEN_GAP, "VISUAL_PROOF=fresh"),
    ("the Jobs page shows the new row", "launcher Jobs API"),
    ("the Documents tab displays the three groups", "VISUAL_PROOF=fresh"),
    ("the owner signs in", "names no third-party account"),
    ("the reply is the right one", "names no third-party account"),
)

_OWNERS = (
    "owner-account:the Google consent for the app's read-only Gmail token needs the owner's sign-in",
    "owner-account:moving real mail to the archive folder in Outlook",
    "owner-account:a real payment goes through on the saved card",
    "owner-account:a test message arrives from Telegram",
    "owner-account:the heating devices follow the new schedule",
    "owner-account:run the script with the real password",
    "owner-account:arming the trace needs the administrator consent (UAC)",
    "owner-account:paste the Google API token into the live .env",
    "owner-account:the Google account page shows the new grant",
)


def check_lane_steps(check: Callable[..., None], run: Callable[..., tuple], fake_gh: type,
                     issue: Callable[..., dict], step_args: list) -> None:
    """Refuse the lane's own steps, keep real third-party work, and trust fresh visual proof."""
    for criterion, words in _LANE_STEPS:
        refusal = rule.gap_refusal("owner-account", criterion)
        check(refusal is not None and words in refusal,
              f"{criterion!r} is the lane's, refused naming {words!r}, got {refusal!r}")
    for text in _OWNERS:
        refusal = rule.gap_refusal(*text.split(":", 1))
        check(refusal is None, f"owner work {text!r} still reaches him, got {refusal!r}")

    def finish(*extra: str) -> tuple:
        fake = fake_gh(issue(labels=("enhancement",)), "added\twebapp/static/views/documents.html\n")
        fake.pr_body = "Test plan\nVISUAL_PROOF=fresh"
        code, out = run(["finish", "demo#7", "--pr", "9", *extra, "--try", "open it", *step_args], fake)
        return code, out, fake.writes()

    code, out, writes = finish("--verified", "no", "--gap", f"owner-account:{_SCREEN_GAP}")
    check(code == 2 and "OWNER_CHECK=refused" in out and not writes,
          f"a screen gap beside fresh visual proof sets no needs-validation ({code}, {out})")
    code, out, writes = finish("--verified", "yes")
    check(code == 0 and "OWNER_CHECK=none" in out and not writes,
          f"UI criteria covered by fresh visual proof: no owner check ({code}, {out})")
    code, out, writes = finish("--verified", "no", "--gap", "owner-account:moving real mail in Outlook")
    check(code == 1 and "APPLIED=yes label=needs-validation" in out,
          f"a real account gap is still marked beside fresh visual proof ({code}, {out})")
