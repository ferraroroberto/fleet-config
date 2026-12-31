"""Where did lane time go? Reads transcripts and gate records, changes nothing.

    python skills/_lib/lane_time/cli.py [--days 14 | --since D --until D] [--repos a,b] [--public] [--out DIR]

The only write is the `--out` folder: the report and the machine-local per-lane data. Exit 0 with a
report, 3 when no lane transcript could be read. Method and discipline: `docs/chief/lane-time.md`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_LIB = Path(__file__).resolve().parent.parent
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))
from fleet_core.fleet_dirs import fleet_root  # noqa: E402
from fleet_core.hooks_state import state_dir  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402

from lane_time import ci, evidence, lanes, render, summary  # noqa: E402

EXIT_OK, EXIT_UNKNOWN = 0, 3
DEFAULT_DAYS = 14


def _when(text: str) -> float:
    """An ISO date or time, read as UTC when it names no zone."""
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()


def _arguments(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Where lane time goes (read-only).")
    parser.add_argument("--days", type=float, default=DEFAULT_DAYS, help="window length, ending at --until")
    parser.add_argument("--since", type=_when, help="window start, ISO; replaces --days")
    parser.add_argument("--until", type=_when, help="window end, ISO; default now")
    parser.add_argument("--repos", help="comma-separated; default the six with most lanes")
    parser.add_argument("--public", action="store_true", help="no paths, hostnames or session ids")
    parser.add_argument("--out", type=Path, help="also write the report and per-lane data here")
    parser.add_argument("--no-ci", action="store_true", help="do not ask gh for CI history")
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--transcripts", type=Path, default=Path.home() / ".claude" / "projects")
    parser.add_argument("--state", type=Path, default=None, help="folder of the gate records")
    parser.add_argument("--repos-root", type=Path, default=fleet_root())
    parser.add_argument("--logs-root", type=Path, default=Path(tempfile.gettempdir()) / "claude" / "s")
    return parser.parse_args(argv)


def measure(args: argparse.Namespace, since: float, until: float) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """The report's numbers and the per-lane records behind them."""
    repos = [r.strip() for r in args.repos.split(",") if r.strip()] if args.repos else None
    collected = lanes.collect(args.transcripts, since, until, repos, args.workers)
    chosen = collected["repos"]
    state = args.state or state_dir()
    histories = {r: evidence.phase_history(args.repos_root / r / "webapp" / "verify-progress-history.log",
                                           since, until) for r in chosen}
    stages = summary.stages(evidence.unit_ledger(state / "gate-unit-ledger.jsonl", since, until), histories,
                            evidence.gate_logs(args.logs_root, chosen, since, until))
    ci_history = {r: None if args.no_ci else ci.ci_runs(args.repos_root / r, since, until) for r in chosen}
    keys = evidence.checkout_repos(args.repos_root, chosen,
                                   [(l["repo"], l["issue"]) for l in collected["lanes"]])
    events = evidence.gate_events(state / "lane-events.jsonl", since, until, keys)
    return summary.summarise(collected, events, stages, ci_history), collected["lanes"]


def main(argv: Optional[Sequence[str]] = None) -> int:
    ensure_utf8_stdio()
    args = _arguments(argv)
    until = args.until or time.time()
    since = args.since or until - args.days * 86400
    data, records = measure(args, since, until)
    stamp = [datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%MZ") for t in (since, until)]
    text = render.render(data, " to ".join(stamp), args.public)
    print(text, end="")
    if args.out:
        raw = json.dumps({"summary": data, "lanes": records}, indent=1)
        # runtime-write-exempt: the caller's own --out folder, the tool's one deliberate write
        args.out.mkdir(parents=True, exist_ok=True)
        # runtime-write-exempt: the report in the caller's --out folder
        (args.out / "report.md").write_text(text, encoding="utf-8")
        # runtime-write-exempt: the per-lane data in the caller's --out folder
        (args.out / "raw.json").write_text(raw, encoding="utf-8")
    return EXIT_OK if data["all"]["lanes"] else EXIT_UNKNOWN


if __name__ == "__main__":
    sys.exit(main())
