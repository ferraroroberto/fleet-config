"""The launcher's three gate settings: the mode, the gate hosts and this PC's gate limit.

Read once per gate from `GET /api/board/chief/settings`. A setting that cannot be read or used
takes today's value (off, no hosts, `guard.MAX_GATES`) and leaves a note saying so, never silently.
A host's SSH destination is machine-local: it is held here to be handed to the runner and never printed.
"""

from __future__ import annotations

import urllib.error
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from chief import launcher_scheme
from chief.timings import FETCH_TIMEOUT, SETTINGS_PATH
from mac_premerge.check import HOST_ENV, mac_host
from port_sampler import guard

OFF, WHEN_BUSY, ALWAYS = "off", "when-busy", "always"
MODES = (OFF, WHEN_BUSY, ALWAYS)
# The launcher's own range: a stored value outside it is not trusted.
MAX_LOCAL_RANGE = range(1, 11)


class Host(NamedTuple):
    alias: str
    destination: str


class Settings(NamedTuple):
    mode: str
    hosts: Tuple[Host, ...]
    max_local: int
    notes: Tuple[str, ...]


def defaults(reason: str) -> Settings:
    return Settings(OFF, (), guard.MAX_GATES, (f"gate_remote_mode={OFF} gate_max_local={guard.MAX_GATES} default: {reason}",))


def _hosts(block: Dict[str, Any], mac: Callable[[], Optional[str]]) -> List[Host]:
    """The saved rows, then the hosts the launcher knows only by alias from this PC's environment."""
    found = []
    for key in ("gate_hosts", "gate_env_hosts"):
        rows = block.get(key)
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            destination = row.get("destination") if key == "gate_hosts" else (
                mac() if row.get("source") == HOST_ENV else None)
            if isinstance(row.get("alias"), str) and isinstance(destination, str) and destination:
                found.append(Host(row["alias"], destination))
    return found


def resolve(block: Dict[str, Any], mac: Callable[[], Optional[str]] = mac_host) -> Settings:
    notes = []
    mode, limit = block.get("gate_remote_mode"), block.get("gate_max_local")
    if mode not in MODES:
        notes.append(f"gate_remote_mode={OFF} default: setting {'missing' if mode is None else 'not usable'}")
        mode = OFF
    if type(limit) is not int or limit not in MAX_LOCAL_RANGE:
        notes.append(f"gate_max_local={guard.MAX_GATES} default: setting {'missing' if limit is None else 'not usable'}")
        limit = guard.MAX_GATES
    return Settings(mode, tuple(_hosts(block, mac)) if mode != OFF else (), limit, tuple(notes))


def read(base_url: str = launcher_scheme.DEFAULT_BASE_URL) -> Settings:
    """The settings as the launcher serves them now; never raises."""
    try:
        reply = launcher_scheme.request(base_url, SETTINGS_PATH, timeout=FETCH_TIMEOUT, origin=launcher_scheme.LANE)
    except urllib.error.HTTPError as exc:
        return defaults(f"launcher chief settings unreadable (HTTP {exc.code})")
    except (OSError, ValueError) as exc:
        return defaults(f"launcher unreachable ({type(exc).__name__})")
    block = reply.get("settings") if isinstance(reply, dict) else None
    if not isinstance(block, dict):
        return defaults("launcher chief settings reply had no settings block")
    return resolve(block)
