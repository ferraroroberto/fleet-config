"""Was what shipped used? The private "Shipped and used" half of /learning-log.

For each feature PR in the window that touched a web app's UI, this reads the
``data-track`` / ``data-track-view`` ids the PR added and counts the taps and
sheet opens each got in the app's local usage log since the merge. The log file
is opened read-only; no app is started, stopped or called.

Usage data is private, so this module is the only reader and nothing it learns
reaches a model or GitHub: the section goes into a machine-local report and a
Telegram message, and stdout carries only the report's path and whether the
message left.

    usage_outcome.py --features <OUT_DIR>/features.json --digest <digest.md>

"Unknown" is its own status with a named reason, never folded into "not used
yet". Stdlib + ``gh`` only.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import json
import os
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

REPO_ROOT = Path(__file__).resolve().parents[3]
NOTIFY_SEND = REPO_ROOT / "hooks" / "notify_send.py"
sys.path.insert(0, str(REPO_ROOT / "skills" / "_lib"))
import git_run  # noqa: E402
from fleet_core import fleet_toml, hooks_state, runtime_files  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402
from repo_preflight import DEFAULT_FLEET_ROOT  # noqa: E402

USED = "used"
NOT_USED = "not used yet"
UNKNOWN = "unknown"

CONTROL = "control"
VIEW = "view"
#: The usage-log event kind and column that record a use of each id kind.
_EVENT_FOR = {CONTROL: ("tap", "control_id"), VIEW: ("view", "view_id")}

#: Apps whose usage log folder is not named after the repo.
LOG_SLUG_OVERRIDES = {"content-management": "recorder"}
LOG_FILENAME = "usage.sqlite3"
# no-drive-path-exempt: the fleet-wide runtime-data root; FLEET_DATA_ROOT overrides it
WINDOWS_DATA_ROOT = Path("C:/sqlite")
#: In a log that records who acted, only these events count as the owner using something.
OWNER_ORIGIN = "owner"
UNRECORDED_ORIGIN = "unknown"
#: No real phone or tablet runs Windows: those rows are a browser emulating one, never anyone's use.
REAL_DEVICE = "NOT (e.device_class IN ('phone', 'tablet') AND e.os_class = 'windows')"
#: Apps whose log also holds test events from before the writing stopped, mapped to the log timestamp
#: the last test writer was fixed. No filter tells those rows apart, so nothing earlier is read; the
#: rows stay in the log, and an entry goes once its cutoff is older than any window anyone reports on.
LOG_TRUSTED_FROM = {"app-launcher-lite": "2026-12-05T07:42:13Z"}

#: Where an app's markup lives when its usage-track table names no paths.
DEFAULT_UI_PATHS = ("app/webapp/static/**", "app/webapp/templates/**")
UI_SUFFIXES = (".html", ".htm", ".jinja", ".jinja2", ".j2", ".js", ".mjs")
# A message of a few dozen lines; the bound only keeps a hung upload from stalling the weekly run.
SEND_TIMEOUT_S = 120

_ID = r"([A-Za-z0-9][A-Za-z0-9._:-]{0,63})"
# Each pattern captures (view marker or None, id). A match followed by `+` is half of a
# built-up id, and one preceded by `[` is a selector that reads an id rather than adding it.
_ID_PATTERNS = (
    re.compile(r"""(?<![\[\w-])data-track(-view)?\s*=\s*\\?["']""" + _ID + r"""\\?["']"""),
    re.compile(r"""\.dataset\.track(View)?\s*=\s*["']""" + _ID + r"""["'](?!\s*\+)"""),
    re.compile(r"""setAttribute\(\s*["']data-track(-view)?["']\s*,\s*["']""" + _ID + r"""["']\s*\)"""),
    re.compile(r"""(?<![\w.\[-])(?:track|["']data-track(-view)?["'])\s*:\s*["']""" + _ID + r"""["'](?!\s*\+)"""),
)

TrackedId = tuple[str, str]  # (CONTROL | VIEW, id)


@dataclass(frozen=True)
class App:
    """What one repo's `.fleet.toml` says about its usage log and markup."""

    paths: tuple[str, ...]
    exclude: tuple[str, ...]
    vendored: tuple[str, ...]


@dataclass
class Outcome:
    """One feature PR's verdict. `counts` is empty unless the log was read."""

    repo: str
    number: int
    title: str
    status: str
    reason: str = ""
    days: int = 0
    counts: list[tuple[str, int]] = field(default_factory=list)
    automated_possible: bool = False


def load_app(checkout: Path) -> tuple[Optional[App], str]:
    """`(app, "")` for a web app with a usage log, `(None, "")` for a repo
    without one, `(None, reason)` when the checkout cannot say which."""
    if not checkout.is_dir():
        return None, "no local checkout"
    data, state = fleet_toml.load_state(checkout)
    if state == "invalid":
        return None, "app declaration unreadable"
    vendored = fleet_toml.table(data, "vendored") or {}
    if "usage_log" not in vendored:
        return None, ""
    track = fleet_toml.table(data, "usage_track_ratchet") or {}
    dests = tuple(str(entry["dest"]) for entry in vendored.values() if isinstance(entry, dict) and entry.get("dest"))
    return App(tuple(track.get("paths") or DEFAULT_UI_PATHS), tuple(track.get("exclude") or ()), dests), ""


def is_ui_file(path: str, app: App) -> bool:
    if not path.endswith(UI_SUFFIXES) or {"tests", "test"} & set(path.split("/")[:-1]):
        return False
    if any(path == dest or path.startswith(dest.rstrip("/") + "/") for dest in app.vendored):
        return False
    if any(fnmatch.fnmatchcase(path, pattern) for pattern in app.exclude):
        return False
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in app.paths)


def tracked_ids(text: str) -> set[TrackedId]:
    """Every constant tracking id `text` puts on a control or a sheet."""
    return {(VIEW if m.group(1) else CONTROL, m.group(2)) for pattern in _ID_PATTERNS for m in pattern.finditer(text)}


def new_tracked_ids(files: Iterable[dict]) -> set[TrackedId]:
    """Ids on lines these file patches add and no patch also removes, so a moved
    or reworded control is not read as a new one."""
    added: list[str] = []
    removed: list[str] = []
    for changed in files:
        for line in (changed.get("patch") or "").splitlines():
            if line.startswith("+"):
                added.append(line[1:])
            elif line.startswith("-"):
                removed.append(line[1:])
    return tracked_ids("\n".join(added)) - tracked_ids("\n".join(removed))


def fetch_pr_files(owner: str, repo: str, number: int) -> Optional[list[dict]]:
    """The PR's changed files with their patches, or `None` when `gh` could not say."""
    args = ["api", f"repos/{owner}/{repo}/pulls/{number}/files?per_page=100", "--paginate", "--slurp"]
    try:
        proc = git_run.run_gh(args, timeout=git_run.GH_LIST_TIMEOUT_S)
        if proc.returncode != 0:
            print(f"{repo}#{number}: gh exit {proc.returncode}: {proc.stderr.strip()[:160]}", file=sys.stderr)
            return None
        return [changed for page in json.loads(proc.stdout) for changed in page]
    except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
        print(f"{repo}#{number}: PR files unreadable: {exc}", file=sys.stderr)
        return None


def pr_owner(url: str) -> Optional[str]:
    """The account in a PR's own URL, so no account name is written down here."""
    found = re.match(r"https://github\.com/([^/]+)/", url or "")
    return found.group(1) if found else None


def log_path(repo: str, data_root: Optional[Path] = None) -> Path:
    """The app's usage log, resolved the way the fleet's runtime-data helper does."""
    slug = LOG_SLUG_OVERRIDES.get(repo, repo)
    if data_root is None:
        own = os.environ.get(f"{slug.replace('-', '_').upper()}_DATA_DIR", "").strip()
        if own:
            return Path(own) / LOG_FILENAME
        shared = os.environ.get("FLEET_DATA_ROOT", "").strip()
        posix = Path.home() / ".local" / "share" / "sqlite"
        data_root = Path(shared) if shared else (WINDOWS_DATA_ROOT if sys.platform == "win32" else posix)
    return data_root / slug / LOG_FILENAME


@dataclass
class LogReading:
    """What the log holds since a merge, for one PR's new ids."""

    counts: dict[TrackedId, int]
    unrecorded: int  # matching events whose actor the log never recorded
    alive: bool      # anything at all was logged since the merge
    has_origin: bool


def read_log(path: Path, ids: Iterable[TrackedId], since: str) -> LogReading:
    """Count each id's events from real devices since `since` (the log's own UTC timestamp shape).

    Raises `FileNotFoundError` for an absent log and `sqlite3.Error` for one
    that cannot be read.
    """
    if not path.is_file():
        raise FileNotFoundError(str(path))
    conn = runtime_files.connect_read_only(f"{path.resolve().as_uri()}?mode=ro", timeout=5.0)
    try:
        has_origin = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'event_origins'").fetchone())
        source = "events e LEFT JOIN event_origins o ON o.event_id = e.id" if has_origin else "events e"
        origin = "COALESCE(o.origin, 'unknown')" if has_origin else f"'{OWNER_ORIGIN}'"
        reading = LogReading({}, 0, False, has_origin)
        for tracked in sorted(ids):
            kind, column = _EVENT_FOR[tracked[0]]
            by_origin = dict(conn.execute(
                f"SELECT {origin}, COUNT(*) FROM {source}"
                f" WHERE e.ts >= ? AND e.kind = ? AND e.{column} = ? AND {REAL_DEVICE} GROUP BY 1",
                (since, kind, tracked[1]),
            ).fetchall())
            reading.counts[tracked] = int(by_origin.get(OWNER_ORIGIN, 0))
            reading.unrecorded += int(by_origin.get(UNRECORDED_ORIGIN, 0))
        alive = f"SELECT 1 FROM events e WHERE e.ts >= ? AND {REAL_DEVICE} LIMIT 1"
        reading.alive = bool(conn.execute(alive, (since,)).fetchone())
        return reading
    finally:
        conn.close()


def judge(outcome: Outcome, ids: set[TrackedId], path: Path, since: str) -> Outcome:
    """Fill `outcome`'s status from the log at `path`."""
    try:
        reading = read_log(path, ids, since)
    except FileNotFoundError:
        outcome.reason = "no usage log on this machine"
        return outcome
    except (OSError, sqlite3.Error) as exc:
        print(f"{outcome.repo}#{outcome.number}: usage log unreadable: {exc}", file=sys.stderr)
        outcome.reason = "usage log unreadable"
        return outcome
    outcome.counts = [(f"{ident} (sheet)" if kind == VIEW else ident, count)
                      for (kind, ident), count in reading.counts.items()]
    outcome.automated_possible = not reading.has_origin
    if any(reading.counts.values()):
        outcome.status = USED
    elif reading.unrecorded:
        outcome.reason = "only events of unrecorded origin"
    elif not reading.alive:
        outcome.reason = "nothing logged since the merge"
    else:
        outcome.status = NOT_USED
    return outcome


FetchFiles = Callable[[str, str, int], Optional[list[dict]]]


def feature_outcome(
    feature: dict, *, fleet_root: Path, now: _dt.datetime,
    data_root: Optional[Path] = None, fetch: FetchFiles = fetch_pr_files,
) -> Optional[Outcome]:
    """One feature PR's verdict, or `None` when it shipped no UI in an app with a usage log."""
    repo, number = feature["repo"], int(feature["number"])
    outcome = Outcome(repo, number, feature.get("title", ""), UNKNOWN)
    app, problem = load_app(fleet_root / repo)
    if app is None:
        outcome.reason = problem
        return outcome if problem else None
    owner = pr_owner(feature.get("url") or "")
    files = fetch(owner, repo, number) if owner else None
    if files is None:
        outcome.reason = "PR diff unreadable"
        return outcome
    ui = [changed for changed in files if is_ui_file(changed.get("filename", ""), app)]
    if not ui:
        return None
    ids = new_tracked_ids(ui)
    if not ids:
        cut = any(changed.get("changes") and not changed.get("patch") for changed in ui)
        outcome.reason = "PR diff unreadable" if cut else "no new tracked control"
        return outcome
    since = feature.get("merged_at") or ""
    try:
        merged = _dt.datetime.fromisoformat(since.replace("Z", "+00:00"))
    except ValueError:
        outcome.reason = "merge time unknown"
        return outcome
    outcome.days = max(0, (now - merged).days)
    since = max(since, LOG_TRUSTED_FROM.get(repo, ""))
    return judge(outcome, ids, log_path(repo, data_root), since)


def _used_line(outcome: Outcome) -> str:
    counts = ", ".join(f"{ident} {count}" for ident, count in outcome.counts)
    marker = " *" if outcome.automated_possible else ""
    return (f"- {outcome.status} · {outcome.repo}#{outcome.number} {outcome.title} · "
            f"{outcome.days}d since merge · {counts}{marker}")


def render(outcomes: list[Outcome]) -> str:
    """The section: one line per measured feature, unknowns grouped by reason."""
    lines = ["## Shipped and used", ""]
    if not outcomes:
        return "\n".join(lines + ["No UI feature shipped in this window."]) + "\n"
    tally = {status: sum(1 for o in outcomes if o.status == status) for status in (USED, NOT_USED, UNKNOWN)}
    lines += [" · ".join(f"{status}: {count}" for status, count in tally.items()), ""]
    measured = [o for status in (USED, NOT_USED) for o in outcomes if o.status == status]
    lines += [_used_line(o) for o in measured]
    reasons: dict[str, list[str]] = {}
    for o in outcomes:
        if o.status == UNKNOWN:
            reasons.setdefault(o.reason, []).append(f"{o.repo}#{o.number}")
    lines += [f"- {UNKNOWN} · {reason}: {', '.join(refs)}" for reason, refs in reasons.items()]
    if any(o.automated_possible for o in measured):
        lines += ["", "* This app's log does not record who acted, so a lane or a test may be among the counts."]
    return "\n".join(lines) + "\n"


def send_telegram(text: str) -> bool:
    """Post `text` to the activity-log chat through the fleet's one transport."""
    try:
        proc = subprocess.run(
            [sys.executable, str(NOTIFY_SEND), "--category", "log"], input=text.encode("utf-8"),
            cwd=str(REPO_ROOT), capture_output=True, timeout=SEND_TIMEOUT_S, creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Telegram send failed: {type(exc).__name__}", file=sys.stderr)
        return False
    return proc.returncode == 0


def main(argv: Optional[list[str]] = None, *, fetch: FetchFiles = fetch_pr_files) -> int:
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser(description="Write the private 'Shipped and used' report for /learning-log.")
    ap.add_argument("--features", required=True, help="features.json written by `gather.py gather`")
    ap.add_argument("--digest", required=True, help="the weekly digest markdown the report opens with")
    ap.add_argument("--fleet-root", type=Path, default=DEFAULT_FLEET_ROOT)
    ap.add_argument("--data-root", type=Path, help="runtime-data root holding <app>/usage.sqlite3")
    ap.add_argument("--state-dir", type=Path, help="where the report is kept (default: hooks state)")
    ap.add_argument("--no-send", action="store_true", help="write the report, send nothing")
    args = ap.parse_args(argv)
    try:
        features = json.loads(Path(args.features).read_text(encoding="utf-8"))
        digest = Path(args.digest).read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(f"cannot read the inputs, no report written: {exc}", file=sys.stderr)
        return 3

    now = _dt.datetime.now(_dt.timezone.utc)
    found = (feature_outcome(f, fleet_root=args.fleet_root, now=now,
                             data_root=args.data_root, fetch=fetch) for f in features)
    section = render([outcome for outcome in found if outcome is not None])

    folder = (args.state_dir or hooks_state.state_dir()) / "learning-log" / now.date().isoformat()
    runtime_files.make_dirs(folder, parents=True, exist_ok=True)
    report = folder / "report.md"
    runtime_files.save_text(report, f"{digest.rstrip()}\n\n{section}", encoding="utf-8")

    sent = "skipped" if args.no_send else ("sent" if send_telegram(f"📓 Learning log\n\n{section}") else "failed")
    print(f"USAGE_REPORT={report}")
    print(f"USAGE_TELEGRAM={sent}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
