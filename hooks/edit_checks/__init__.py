"""Hooks that check a file right after an edit lands (`PostToolUse` on edits).

Each module is its own hook entry point, run as `run-hook.ps1 -Hook edit_checks/<module>`;
it puts `hooks/` on `sys.path` itself to import `_lib`.
"""
