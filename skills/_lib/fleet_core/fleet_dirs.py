"""The fleet root and its repos, as this repo's Python asks for them.

A thin front to the vendored resolver ``src/fleet_paths.py``, which owns the rules (environment,
``~/.fleet/fleet.toml``, then the ``.fleet.toml`` marker above this checkout) and answers ``unknown``
rather than guess. Two things are added here, once, for every caller:

- the resolver is loaded from its file, never as ``src.fleet_paths``: some callers run beside another
  app's ``src`` package, which would shadow this repo's;
- an ``unknown`` answer falls back to ``LEGACY_ROOT`` and says so in the log, so a machine without a
  written answer keeps working.

Paths come back resolved, links and junctions followed, so they compare equal to a path built from
``Path(__file__).resolve()`` whichever drive spelling the answer used.

stdlib only.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from pathlib import Path
from types import ModuleType

log = logging.getLogger(__name__)

RESOLVER = Path(__file__).resolve().parents[3] / "src" / "fleet_paths.py"
_MODULE_NAME = "_fleet_config_fleet_paths"

# no-drive-path-exempt: the last fallback when the resolver answers unknown
# user-path-exempt: the fleet folder of the main machine, holding no user name
LEGACY_ROOT = Path("E:/automation")


def _resolver() -> ModuleType:
    cached = sys.modules.get(_MODULE_NAME)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(_MODULE_NAME, RESOLVER)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load the fleet path resolver from {RESOLVER}")
    module = importlib.util.module_from_spec(spec)
    # Registered before it runs: `dataclass` looks its own module up in `sys.modules`.
    sys.modules[_MODULE_NAME] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[_MODULE_NAME]
        raise
    return module


def fleet_root() -> Path:
    """The folder holding the fleet's repos."""
    found = _resolver().fleet_root()
    if found.path is None:
        log.warning("⚠️ fleet root unknown (%s); using %s", found.reason, LEGACY_ROOT)
        return LEGACY_ROOT
    return found.path.resolve()


def repo_dir(name: str) -> Path:
    """A fleet repo's checkout; where it would be when it is on neither root, so callers test for it."""
    found = _resolver().repo(name)
    if found.path is not None:
        return found.path.resolve()
    legacy = LEGACY_ROOT / name
    if legacy.is_dir():
        log.info("ℹ️ %s unresolved (%s); using %s", name, found.reason, legacy)
        return legacy
    return fleet_root() / name
