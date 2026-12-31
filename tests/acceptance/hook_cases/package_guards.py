"""Hook-matrix cases for the installed fleet-package write rule (`package_guard/rule.py`)."""
from __future__ import annotations

from typing import List

from acceptance.hook_cases import Case

_APP = "C:/sample/app"
_PKG = f"{_APP}/.venv/Lib/site-packages/fleet_helpers"
_MOD = f"{_PKG}/modules/build_info.py"
_REL = ".venv/Lib/site-packages/fleet_helpers/modules/build_info.py"

_EDIT_HOOK = "branch_before_edit_guard"
_SHELL_HOOK = "venv_discipline"


def _edit(tool: str, key: str, path: str, expected: int, label: str) -> Case:
    return (f"package_guard: {label}", _EDIT_HOOK,
            {"tool_name": tool, "cwd": _APP, "tool_input": {key: path}}, expected)


def _shell(tool: str, command: str, expected: int) -> Case:
    verdict = "block" if expected else "allow"
    return (f"package_guard: {command} -> {verdict}", _SHELL_HOOK,
            {"tool_name": tool, "cwd": _APP, "tool_input": {"command": command}}, expected)


PACKAGE_GUARD_CASES: List[Case] = [
    _edit("Edit", "file_path", _MOD, 2, "Edit inside fleet_helpers -> block"),
    _edit("Write", "file_path", _REL, 2, "relative Write inside fleet_helpers -> block"),
    _edit("MultiEdit", "file_path", _MOD.replace("/", "\\"), 2, "backslash MultiEdit -> block"),
    _edit("NotebookEdit", "notebook_path", f"{_PKG}/demo.ipynb", 2, "NotebookEdit -> block"),
    _edit("Write", "file_path", f"{_APP}/.venv/lib/python3.12/site-packages/fleet_ratchets-7.0.0.dist-info/RECORD",
          2, "Write to a POSIX-layout dist-info -> block"),
    _edit("Edit", "file_path", f"{_APP}/.venv/Lib/site-packages/requests/api.py",
          0, "Edit inside another package -> allow"),
    _edit("Edit", "file_path", f"{_APP}/src/fleet_helpers/x.py", 0, "Edit of the app's own folder -> allow"),
    _edit("Read", "file_path", _MOD, 0, "Read inside fleet_helpers -> allow"),
    *[_shell(tool, command, 2) for tool, command in (
        ("Bash", f"echo x > {_REL}"),
        ("Bash", f"sed -i s/a/b/ {_REL}"),
        ("Bash", f"cp fix.py {_REL}"),
        ("Bash", f"cat <<'EOF' | tee {_REL}\nx\nEOF"),
        ("Bash", f"cat > {_REL} <<'EOF'\nx\nEOF"),
        ("Bash", f"bash -c 'rm {_REL}'"),
        ("PowerShell", f"Set-Content -Path '{_MOD}' -Value 'x'"),
        ("PowerShell", f"Copy-Item fix.py -Destination {_MOD}"),
        ("PowerShell", f"Remove-Item {_MOD}"),
        ("PowerShell", f"Move-Item {_MOD} C:/sample/out/x.py"),
    )],
    *[_shell(tool, command, 0) for tool, command in (
        ("Bash", f"cat {_REL}"),
        ("Bash", f"sed -n 1,20p {_REL}"),
        ("Bash", f"cp {_REL} C:/sample/out/copy.py"),
        ("Bash", f"diff {_REL} fix.py > C:/sample/out/out.diff"),
        ("Bash", f"grep -E 'a|rm {_REL}' notes.md"),
        ("Bash", f"echo 'do not write > {_REL}'"),
        ("PowerShell", f"Get-Content {_MOD}"),
        ("PowerShell", f"Set-Content C:/sample/out/note.txt '{_REL} is installed'"),
        ("PowerShell", r"& .\.venv\Scripts\python.exe -m pip install fleet-helpers==1.6.0"),
    )],
]
