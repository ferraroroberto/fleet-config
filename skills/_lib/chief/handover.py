"""`chief_ops.py handover append`: the one command that writes the chief's handover log.

The chief's `chief-handover.md` is append only: `/handover-distill` reads it and never
writes it, and `hooks/chief_handover_sessionstart.py` trusts the recorded offset only
while the log's first bytes still hash the same. So the verb opens the file in append
mode and adds one timestamped block; earlier bytes are never touched. It is also the
only thing that clears `self-compact`'s stale-log refusal, for a chief whose harness has
no file-edit tool.

stdlib only.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fleet_core import runtime_files  # noqa: E402
from fleet_core.hooks_state import state_dir  # noqa: E402

LOGGER = logging.getLogger("chief_handover")

LOG_FILENAME = "chief-handover.md"


def append(state: Path, text: str, *, now: Optional[float] = None) -> Tuple[int, str]:
    """`(exit code, result line)`: `text` as one timestamped block at the end of the live log.

    Append mode only, so earlier bytes never change. A state folder under a code folder is
    refused by `runtime_files`, which keeps a stray `CLAUDE_HOOKS_STATE_DIR` from writing into a checkout.
    """
    body = text.replace("\r\n", "\n").strip()
    if not body:
        return 1, "HANDOVER_APPEND=failed reason=the text is empty"
    stamp = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    block = f"\n### {stamp}\n{body}\n".encode("utf-8")
    try:
        runtime_files.make_dirs(state, parents=True, exist_ok=True)
        with runtime_files.open_for_write(state / LOG_FILENAME, "ab") as handle:
            handle.write(block)
    except (OSError, ValueError) as exc:
        LOGGER.warning("❌ handover append failed: %s", exc)
        reason = f"{type(exc).__name__}: {exc}".encode("ascii", "replace").decode("ascii")
        return 1, f"HANDOVER_APPEND=failed reason={reason}"
    LOGGER.info("ℹ️ handover append: %d bytes", len(block))
    return 0, f"HANDOVER_APPENDED={len(block)}"


def cmd_append(args: argparse.Namespace) -> int:
    try:
        text = Path(args.file).read_text(encoding="utf-8") if args.file else args.text or ""
    except (OSError, UnicodeDecodeError) as exc:
        print(f"HANDOVER_APPEND=failed reason=cannot read {args.file} ({type(exc).__name__})")
        return 1
    code, line = append(state_dir(), text)
    print(line)
    return code


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Mount `handover append` on the `chief_ops.py` parser."""
    group = sub.add_parser("handover", help="write the chief's handover log (append only)")
    acts = group.add_subparsers(dest="handover_action", required=True)
    a = acts.add_parser("append", help="append one timestamped block to the live log; never rewrites earlier text")
    a.add_argument("text", nargs="?", default=None, help="the block to append")
    a.add_argument("--file", default="", help="read the block from this file instead of the argument")
    a.set_defaults(func=cmd_append)
