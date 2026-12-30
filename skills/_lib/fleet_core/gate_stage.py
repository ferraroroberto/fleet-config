"""Publish how far a gate has got, in its in-flight marker.

`gate_evidence.py run` keeps one marker per running gate and names it to the command it runs in ``STAGE_ENV``. The
runner calls `stage` as each stage starts; `stage`, `stage_index` (from 1), `stage_total` and `stage_started` join the
marker's own keys. A marker without them means the stage is unknown.

The helper itself calls `phase`: ``cheap`` while the cheap checks run, then ``queued`` once the gate asks for a slot
or a host. The key stays for the rest of the run, so it never says on its own that the gate is still waiting.

Advisory only: with no marker named it does nothing, and a write that fails never reaches the gate's result.

stdlib only.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fleet_core import hooks_state

log = logging.getLogger(__name__)

STAGE_ENV = "FLEET_GATE_STAGE_FILE"
STAGE_KEYS = ("stage", "stage_index", "stage_total", "stage_started")
# A reader holding the marker open makes Windows refuse the replace for a moment.
REPLACE_RETRIES = 5


def take() -> Optional[Path]:
    """The marker named for this process, removed from the environment so no process it starts writes there."""
    value = os.environ.pop(STAGE_ENV, "")
    return Path(value) if value else None


def stage(name: str, index: int, total: int, path: Optional[Path] = None) -> None:
    """Record that stage ``index`` of ``total`` starts now, in ``path`` or else the marker ``STAGE_ENV`` names."""
    named = os.environ.get(STAGE_ENV, "")
    target = path or (Path(named) if named else None)
    if target is None:
        return
    values = (name, index, total, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    _publish(target, dict(zip(STAGE_KEYS, values)), f"stage '{name}'")


def phase(name: str, path: Path) -> None:
    """Record that the gate whose marker is ``path`` has entered phase ``name``."""
    _publish(path, {"phase": name}, f"phase '{name}'")


def _publish(target: Path, keys: dict, what: str) -> None:
    """Merge ``keys`` into the marker ``target``; a failure is logged, never raised."""
    try:
        row = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(row, dict):
            raise ValueError("the marker is not an object")
    except (OSError, ValueError) as exc:
        log.warning("⚠️ gate %s not published: %s", what, type(exc).__name__)
        return
    try:
        _write(target, {**row, **keys})
    except OSError as exc:
        log.warning("⚠️ gate %s not published: %s", what, type(exc).__name__)
        # What is left behind is over: a reader must see none rather than that one.
        try:
            _write(target, {key: value for key, value in row.items() if key not in keys})
        except OSError:
            pass


def _write(target: Path, row: dict) -> None:
    hooks_state.atomic_write_text(target, json.dumps(row), replace_retries=REPLACE_RETRIES)
