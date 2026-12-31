"""The standby's machine-local facts, read from one TOML file outside every repo.

The file sits in `%LOCALAPPDATA%/fleet-standby/`, never in `~/.fleet`: `install.ps1` refuses a
`~/.fleet` that holds files it did not write. It is also never in a repo folder, where a restored
backup of the main machine would overwrite it. A machine without the file is not a standby, and
every command refuses there.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[3]
HOME_ENV = "FLEET_STANDBY_HOME"
CONFIG_NAME = "config.toml"
LIVE_NAME = "live.json"
REPORT_NAME = "last-drill.json"

#: The `[restore]` keys, in restore order, and the backup leg each one must point at.
LEGS: Dict[str, str] = {
    "repos": "repos",
    "claude_sessions": "transcripts",
    "codex_sessions": "codex-sessions",
    "runtime_data": "runtime-data",
}

_PORT_KEYS = ("webapp_port", "session_host_port", "whisper_port")


class ConfigError(Exception):
    """The standby config is absent or unusable; the message says which."""


class State(StrEnum):
    """How one step ended. `UNKNOWN` is a fact that could not be established, never a pass."""

    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class Step:
    name: str
    state: State
    detail: str


@dataclass(frozen=True)
class StandbyConfig:
    legs: Dict[str, Path]
    main_addresses: Tuple[str, ...]
    main_ports: Tuple[int, ...]
    witnesses: Tuple[Tuple[str, int], ...]
    start: Tuple[str, ...]
    max_age_hours: float


@dataclass(frozen=True)
class Project:
    name: str
    path: Path
    table: Dict[str, Any]

    @property
    def ports(self) -> List[int]:
        return [int(self.table[key]) for key in _PORT_KEYS if key in self.table]


def standby_home() -> Path:
    override = os.environ.get(HOME_ENV)
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise ConfigError("LOCALAPPDATA is not set, so the standby config cannot be located")
    return Path(local) / "fleet-standby"


def _witness(text: str) -> Tuple[str, int]:
    host, sep, port = text.rpartition(":")
    if not sep or not host or not port.isdigit():
        raise ConfigError(f"[main] witnesses: expected host:port, got {text!r}")
    return host, int(port)


def _filled(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "<" not in value


def load(path: Optional[Path] = None) -> StandbyConfig:
    path = path or standby_home() / CONFIG_NAME
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"this machine is not set up as a standby: {path} does not exist") from None
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path} cannot be read: {exc}") from exc
    restore, main = data.get("restore", {}), data.get("main", {})
    problems = [f"[restore] {key}" for key in LEGS if not _filled(restore.get(key))]
    problems += [f"[main] {key}" for key in ("addresses", "witnesses")
                 if not main.get(key) or not all(_filled(item) for item in main[key])]
    if not main.get("ports"):
        problems.append("[main] ports")
    if problems:
        raise ConfigError(f"{path} has no usable value for: {', '.join(problems)}")
    return StandbyConfig(
        legs={key: Path(restore[key]).expanduser() for key in LEGS},
        main_addresses=tuple(main["addresses"]),
        main_ports=tuple(int(port) for port in main["ports"]),
        witnesses=tuple(_witness(item) for item in main["witnesses"]),
        start=tuple(data.get("promote", {}).get("start", ("app-launcher",))),
        max_age_hours=float(restore.get("max_age_hours", 48)),
    )


def load_projects(fleet_root: Path, repo_root: Path = REPO_ROOT) -> List[Project]:
    """Every fleet repo, from the machine-local `projects.toml`, or the tracked example before it exists.

    A project is placed at `<fleet root>/<folder name>`, so the list works before the paths are checked.
    """
    local = repo_root / "hooks" / "projects.toml"
    source = local if local.is_file() else local.with_name("projects.toml.example")
    try:
        data = tomllib.loads(source.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{source} cannot be read: {exc}") from exc
    return [
        Project(name=Path(table["cwd_prefix"]).name, path=fleet_root / Path(table["cwd_prefix"]).name, table=table)
        for table in data.values() if isinstance(table, dict) and table.get("cwd_prefix")
    ]


def path_problem(projects: List[Project]) -> str:
    """Why the main machine's absolute paths would not resolve here, or an empty string.

    Restored config, Jobs and session folders all name the fleet folder by the main machine's path.
    """
    for project in projects:
        declared = Path(project.table["cwd_prefix"])
        if project.path.is_dir() and not (declared.is_dir() and os.path.samefile(declared, project.path)):
            return (f"{declared.as_posix()} does not lead to {project.path.as_posix()}; restored files name the "
                    f"first path, so give this machine the same one (a junction or `subst` is enough)")
    return ""
