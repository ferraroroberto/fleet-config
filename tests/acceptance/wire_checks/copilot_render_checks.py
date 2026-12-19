"""Copilot hook placeholder rendering for both venv checkouts and fresh clones."""
from __future__ import annotations

import tempfile
from pathlib import Path

from acceptance.shared import PYTHON, REPO, _Checker

_VENV_PYTHON_PLACEHOLDER = "{{REPO}}/.venv/Scripts/python.exe"


def render_hook_placeholders_in_tree(
    text: str, repo: Path = REPO, fallback_python: str = PYTHON,
) -> str:
    """Render a tracked hook command's `{{REPO}}`/`{{HOME}}` to `repo`.

    Uses `repo`'s `.venv` python when present; in a fresh clone without `.venv`,
    resolves the venv python placeholder to `fallback_python` so hermetic runs
    still execute the tracked command. The `{{HOME}}`-relative hook path is
    replaced by the probe substitutions before anything runs.
    """
    if not (repo / ".venv" / "Scripts" / "python.exe").is_file():
        text = text.replace(_VENV_PYTHON_PLACEHOLDER, Path(fallback_python).as_posix())
    return text.replace("{{REPO}}", repo.as_posix()).replace("{{HOME}}", repo.as_posix())


def copilot_hook_render_cases(check: _Checker, raw_cmd: str) -> str:
    """Assert placeholder rendering for both a venv checkout and a fresh clone, then return this tree's command."""
    with tempfile.TemporaryDirectory(prefix="copilot-render-") as tmp:
        with_venv = Path(tmp) / "with-venv"
        venv_py = with_venv / ".venv" / "Scripts" / "python.exe"
        venv_py.parent.mkdir(parents=True)
        venv_py.write_bytes(b"")
        rendered_venv = render_hook_placeholders_in_tree(raw_cmd, repo=with_venv)
        check(
            "copilot hook: renders {{REPO}}/.venv python when the checkout has a .venv",
            f"'{venv_py.as_posix()}'" in rendered_venv and "{{" not in rendered_venv,
            rendered_venv,
        )

        no_venv = Path(tmp) / "fresh-clone"
        no_venv.mkdir()
        rendered_clone = render_hook_placeholders_in_tree(raw_cmd, repo=no_venv)
        fallback = Path(PYTHON).as_posix()
        check(
            "copilot hook: falls back to hook PYTHON when the checkout has no .venv",
            Path(PYTHON).is_file()
            and f"'{fallback}'" in rendered_clone
            and (no_venv / ".venv").as_posix() not in rendered_clone
            and "{{" not in rendered_clone,
            rendered_clone,
        )
    return render_hook_placeholders_in_tree(raw_cmd)
