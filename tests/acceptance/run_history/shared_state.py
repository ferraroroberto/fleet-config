"""The gate units that touch something outside their own process, temp folder and hooks-state dir.

A parallel run gives every worker its own temp root and hooks-state dir, so most units cannot meet. The ones
named here still share something, and run one at a time in the serial lane beside the parallel units. A unit that
starts to write outside its temp folder, bind a fixed port or read machine state another unit changes gets a row
with the reason. A row naming no unit is an error, so the table cannot rot.
"""
from __future__ import annotations

from typing import Dict, Iterable, List

_FREE_PORT = "picks a free TCP port, lets it go and has a stub server bind it later, so two such units can pick the same one"

SERIAL_UNITS: Dict[str, str] = {
    "design_review_web_browser": _FREE_PORT,
    "tray_lifecycle_checkouts": _FREE_PORT,
    "tray_lifecycle_reexec": _FREE_PORT,
    "tray_lifecycle_restart": _FREE_PORT,
    "tray_lifecycle_spare": _FREE_PORT,
    "tray_lifecycle_spelling": _FREE_PORT,
}


def unknown_rows(units: Iterable[str]) -> List[str]:
    """Rows of the table that name no unit of this gate."""
    return sorted(set(SERIAL_UNITS) - set(units))
