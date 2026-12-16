"""Pin the Copilot CLI sub-agents that leave the session's model.

``--model`` and the saved ``model`` setting cover the main session only: a built-in sub-agent with a
model list of its own, or one that picks a contrasting model, runs on that instead. The CLI reads
``subagents.agents.<name>.model`` from its ``settings.json``, and ``copilot config`` refuses to write
that key, so this merges it into the file. No setting already there is printed.

    python subagent_models.py [--remove]    # run by install.ps1 / uninstall.ps1
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from config_edit import atomic_write  # noqa: E402

# Which built-ins need a pin is seen per CLI release in `--usage-output-file`'s per-agent models;
# the others inherit the session's model.
AGENTS = ("explore", "research", "rubber-duck")
MODEL_FILE = Path(__file__).resolve().parent / "default-model.txt"


def settings_path() -> Path:
    """The CLI's user settings file, respecting ``COPILOT_HOME``."""
    home = os.environ.get("COPILOT_HOME")
    return (Path(home) if home else Path.home() / ".copilot") / "settings.json"


def _pin(agents: dict, model: str) -> None:
    for name in AGENTS:
        agents.setdefault(name, {})["model"] = model


def _unpin(agents: dict, model: str) -> None:
    for name in AGENTS:
        if agents.get(name, {}).get("model") == model:
            del agents[name]["model"]
            if not agents[name]:
                del agents[name]


def _rewrite(path: Path, model: str, edit: "Callable[[dict, str], None]", done: str) -> str:
    """``OK`` when nothing had to change, ``done`` when the file now reads back as edited, else ``UNKNOWN``."""
    try:
        text = path.read_text(encoding="utf-8-sig") if path.exists() else "{}"
        data = json.loads(text)
        before = json.dumps(data, sort_keys=True)
        agents = data.setdefault("subagents", {}).setdefault("agents", {})
        edit(agents, model)
        if not agents:
            del data["subagents"]["agents"]
        if not data["subagents"]:
            del data["subagents"]
        if json.dumps(data, sort_keys=True) == before:
            return "OK"
        atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        written = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError, TypeError):
        # Unreadable, commented or oddly shaped: leave the file as it is.
        return "UNKNOWN"
    return done if written == data else "UNKNOWN"


def apply(path: Path, model: str) -> str:
    """Set every pinned sub-agent to ``model``."""
    return _rewrite(path, model, _pin, "INSTALL")


def remove(path: Path, model: str) -> str:
    """Unset the pins that still hold ``model``; one chosen since stays."""
    return _rewrite(path, model, _unpin, "REMOVED")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--remove", action="store_true", help="unset the pins instead")
    args = parser.parse_args()
    model = MODEL_FILE.read_text(encoding="utf-8").strip()
    status = (remove if args.remove else apply)(settings_path(), model)
    line = f"{status:<8}copilot sub-agent model ({model}: {', '.join(AGENTS)})"
    if status == "UNKNOWN":
        line += "; not confirmed, check with: copilot config subagents"
    print(line)
    return 1 if status == "UNKNOWN" else 0


if __name__ == "__main__":
    sys.exit(main())
