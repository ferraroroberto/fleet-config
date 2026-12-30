"""Publish which stage a running gate is in, in its in-flight marker.

`gate_evidence.py run` keeps one marker per running gate and names it to the command it runs in ``STAGE_ENV``. The
runner calls `stage` as each stage starts; `stage`, `stage_index` (from 1), `stage_total` and `stage_started` join the
marker's own keys. A marker without them means the stage is unknown.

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
    try:
        row = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(row, dict):
            raise ValueError("the marker is not an object")
    except (OSError, ValueError) as exc:
        log.warning("⚠️ gate stage '%s' not published: %s", name, type(exc).__name__)
        return
    try:
        _write(target, {**row, **dict(zip(STAGE_KEYS, values))})
    except OSError as exc:
        log.warning("⚠️ gate stage '%s' not published: %s", name, type(exc).__name__)
        # The stage left behind is over: a reader must see none rather than that one.
        try:
            _write(target, {key: value for key, value in row.items() if key not in STAGE_KEYS})
        except OSError:
            pass


def _write(target: Path, row: dict) -> None:
    hooks_state.atomic_write_text(target, json.dumps(row), replace_retries=REPLACE_RETRIES)
