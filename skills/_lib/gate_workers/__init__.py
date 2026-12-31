"""One worker limit for all the gates running on this machine (``docs/skills/gate-evidence.md``).

``env_for`` is what ``gate_evidence.py run`` adds to a gate that holds a slot. The gate's parallel stages then take
worker tokens (``on_path/fleet_gate_tokens.py``) from one folder, so all of them together stay within ``limit``.
A repo whose venv has pytest-xdist also gets the pytest plugin beside it, with nothing to adopt.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional

from fleet_core import runtime_files
from fleet_core.hooks_state import state_dir

from gate_workers.on_path import fleet_gate_tokens as tokens

# A gate worker is a tree of short-lived processes; measured over a whole run, it keeps about 1.3 cores busy.
CORES_PER_WORKER = 1.5
MIN_LIMIT = 2
TOKEN_DIRNAME = "gate-workers"
PLUGIN = "fleet_gate_workers"


def limit_for(cores: int) -> int:
    """The workers all gates on a machine with ``cores`` may run together."""
    return max(MIN_LIMIT, int(cores / CORES_PER_WORKER))


def _has_xdist(repo: Path) -> bool:
    venv = repo / ".venv"
    return (venv / "Lib" / "site-packages" / "xdist").is_dir() or any(venv.glob("lib/python*/site-packages/xdist"))


def env_for(repo: Path, gates: int, base: Mapping[str, str], say: Callable[[str], None],
            folder: Optional[Path] = None) -> Dict[str, str]:
    """The variables that put a gate of ``repo`` under the shared limit; ``gates`` may run at once."""
    limit = limit_for(os.cpu_count() or 1)
    folder = folder or state_dir() / TOKEN_DIRNAME
    try:
        runtime_files.make_dirs(folder, parents=True, exist_ok=True)
        for name in tokens.file_names(limit):
            runtime_files.touch_file(folder / name)
    except OSError as exc:
        say(f"⚠️ GATE_WORKERS=unknown the token folder could not be written ({type(exc).__name__}); "
            "this gate runs outside the shared limit")
        return {}
    env = {tokens.ENV: f"{limit};{max(1, limit // max(1, gates))};{folder}"}
    # The plugin is named only where it can matter: pytest stops on a plugin it cannot import.
    if _has_xdist(repo):
        on_path = str(Path(tokens.__file__).parent)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [base.get("PYTHONPATH"), on_path]))
        env["PYTEST_PLUGINS"] = ",".join(filter(None, [base.get("PYTEST_PLUGINS"), PLUGIN]))
    return env
