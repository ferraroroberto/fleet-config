"""Hook-matrix cases for the private-repo-name rule on public GitHub posts (`private_names/rule.py`).

Every name is synthetic: `hook_env` pins the listing to `tests/fixtures/private_names/listing.json`.
"""
from __future__ import annotations

from typing import List

from acceptance.hook_cases import Case
from acceptance.shared import REPO

_BODIES = (REPO / "tests" / "fixtures" / "private_names").as_posix()
_NAMING = f"{_BODIES}/naming_body.md"
_COUNTING = f"{_BODIES}/counting_body.md"
_PUBLIC = "-R acme/widget"
_API = "gh api repos/acme/widget/issues"


def _post(tool: str, command: str, expected: int) -> Case:
    shown = command.replace(f"{_BODIES}/", "")
    return (f"private_names: {tool}: {shown!r} -> {'block' if expected else 'allow'}", "secret_scan_guard",
            {"tool_name": tool, "cwd": str(REPO), "tool_input": {"command": command}}, expected)


PRIVATE_NAME_CASES: List[Case] = [
    *[_post("Bash", command, 2) for command in (
        f"gh issue create {_PUBLIC} --title t --body-file {_NAMING}",
        f"gh issue comment 5 {_PUBLIC} --body-file {_NAMING}",
        f"gh issue edit 5 {_PUBLIC} -F {_NAMING}",
        f"gh pr create {_PUBLIC} --title 'sync secret-garden' --body x",
        f"gh pr review 5 {_PUBLIC} --comment -b 'as in acme/secret-garden#4'",
        f"{_API}/5/comments -f body='see secret-garden'",
        f"{_API}/comments/9 -X PATCH -F body=@{_NAMING}",
    )],
    _post("PowerShell", f"gh issue comment 5 {_PUBLIC} --body-file '{_NAMING}'", 2),
    *[_post("Bash", command, 0) for command in (
        f"gh issue comment 5 {_PUBLIC} --body-file {_COUNTING}",
        f"gh issue comment 5 -R acme/secret-garden --body-file {_NAMING}",
        f"gh issue comment 5 {_PUBLIC} --body 'notes on the secret garden'",
        "gh api repos/acme/secret-garden/issues/5/comments -f body='see secret-garden'",
        f"{_API}/5/comments --jq '.[] | select(.body | test(\"secret-garden\"))'",
        "gh issue view 5 -R acme/secret-garden",
    )],
]
