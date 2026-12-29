"""Checks for an issue shipped by a PR in another repo, run by `test_owner_check.py`.

The issue is read and written in its own repo; the PR's files, body and link come from the PR's.
"""

from __future__ import annotations

from typing import Any, Callable, List

from owner_check import block, github, reclassify, repair

FAR_PROOF = f"https://github.com/{github.OWNER}/other/pull/9"


def check_cross_repo(check: Callable[..., None], run: Callable[..., tuple], fake_gh: type,
                     issue: Callable[..., dict], step_args: List[str]) -> None:
    """Drive finish, reclassify and repair across two repos on the suite's fake `gh`."""

    def pr_reads(fake: Any) -> List[str]:
        return [a for c in fake.calls if c[0] == "api" for a in c if a.startswith("repos/")]

    for spelled in ("other#9", f"{github.OWNER}/other#9"):
        fake = fake_gh(issue(), "modified\tsrc/app.py\n")
        code, out = run(["finish", "demo#7", "--pr", spelled, "--verified", "no", "--gap", "device:the mic level moves",
                         "--try", "open it", *step_args], fake)
        wanted = [f"repos/{github.OWNER}/other/pulls/9/files", f"repos/{github.OWNER}/other/pulls/9"]
        check(code == 1 and pr_reads(fake) == wanted,
              f"finish --pr {spelled} reads the PR from its own repo ({code}, {out}, {fake.calls})")
        check({c[c.index("--repo") + 1] for c in fake.calls if "--repo" in c} == {f"{github.OWNER}/demo"},
              f"the issue is still read and written in its own repo ({fake.calls})")
        check(bool(fake.comments) and block.parse_block(fake.comments[0])["proof"] == [FAR_PROOF],
              f"the proof link is the PR's repo ({fake.comments})")

    seen: list = []
    item = {"reason": "adds a new page or view (x.html)", "proof": [FAR_PROOF], "block": True}
    reclassify.reclassify(item, {"labels": ["enhancement"], "title": "t", "body": ""},
                          lambda repo, pr: seen.append((repo, pr)) or [])
    check(seen == [("other", 9)], f"reclassify reads the diff from the proof link's repo, got {seen}")

    far_issue = issue(labels=("chore", "needs-validation"))
    far_issue["closedByPullRequestsReferences"] = [{"url": FAR_PROOF}]
    fake = fake_gh(far_issue)
    original = github._gh
    github._gh = fake
    try:
        repair.repair_one({"repo": "demo", "number": 7, "kind": block.VALIDATE_AFTER, "ref": "demo#7"}, False,
                          "2026-11-30")
    finally:
        github._gh = original
    check(pr_reads(fake) == [], f"repair never quotes another repo's PR into the issue, got {fake.calls}")
