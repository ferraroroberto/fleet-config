"""Let Grok Bot talk to launcher sessions: send text in, read recent output back.

Grok Bot is the owner's phone front door. Its local commands run on "Always allow",
so no human tap guards a call and everything below is the guard. Four verbs:

    relay.py ask --file <path>              pass the file's text to the standing chief and confirm delivery
    relay.py send <session> --file <path>   deliver the file's text to a live session
    relay.py read <session> [--tail N]      print the session's last reply, credentials redacted
    relay.py skip                           record that the owner's last turn held no request (small talk)

`ask` is the default for an owner request. It applies every `send` refusal, then judges delivery with
the chief's own `say --verify` check and prints one verdict line, `DELIVERED`, `PENDING`, `STRANDED` or
`UNKNOWN`, with a receipt id the log also records. Only `DELIVERED` exits 0.

`skip` sends nothing: it only logs a `skip` line, which `audit.py` counts as `no_relay` instead of a miss.

`<session>` is the 8-character id the board prints, a full id, or the word `chief` for the standing chief
(whose id `sessions` hides). Every live PTY session is a valid target, the `telegram:*` channel sessions
and the chief included.

`send` refuses, before anything is sent and with a distinct `REFUSED reason=` line each time:
the app-launcher Grok Bot switch off (`disabled`) or unreadable (`unknown`), an empty or unreadable file, text that looks like a credential, a destructive steer (discard work,
delete or adopt a branch, tear down a worktree, force-push: those stay with the owner in the launcher
terminal), a session that is not live or a prefix that names several, a board that cannot be read, and a
call log that cannot be written. Text that passes goes in under a one-line sender tag, so the receiving
session knows it did not come from the owner's keyboard.

Every call appends one line to `grokbot-relay.log` in the hooks state directory (`audit.py` reads it): time, verb, the target's
board label, the outcome, a length and, for `ask`, the receipt id. Never the message body, never a session id.
"""

from __future__ import annotations

import argparse
import logging
import re
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# A direct run starts without `skills/_lib` on the path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from chief import commands, launcher, rails, steer_delivery  # noqa: E402
from fleet_core import hooks_state  # noqa: E402
from git_run import run_git  # noqa: E402

from grokbot import refusals, switch  # noqa: E402

logger = logging.getLogger("fleet_chief")

REPO = Path(__file__).resolve().parents[3]
LOG_NAME = "grokbot-relay.log"
SENDER_TAG = "[from Grok Bot: relayed from the owner's phone app, not typed at this keyboard]"
DEFAULT_TAIL_CHARS = 4000
BOARD_BUCKETS = ("claude_turn", "your_turn", "other")
CHIEF_ALIAS = "chief"
# The verdicts `say --verify` gives for a request that did not demonstrably arrive; anything else it
# prints with a non-zero code is reported as UNKNOWN, never as delivered.
NOT_DELIVERED = ("PENDING", "STRANDED", "UNKNOWN")


def log_path() -> Path:
    return hooks_state.state_dir() / LOG_NAME


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _in_tracked_tree(path: Path) -> bool:
    """True when `path` sits inside the repo and git does not ignore it.

    The live state directory is `~/.claude/hooks/state`, and `~/.claude/hooks` is a junction into this
    repo's `hooks/`, so it resolves inside the repo by design; it is the gitignored folder meant for
    runtime output. Only a location git would track counts as beside the code. Git failing to answer
    (exit 128) is not confirmed, so it refuses like a tracked path.
    """
    if not _inside(path, REPO):
        return False
    return run_git(["-C", str(REPO), "check-ignore", "-q", str(path.resolve())]).returncode != 0


def log_problem() -> str:
    """Why the call log cannot take a line, else an empty string. The log must not land in a tracked code folder."""
    path = log_path()
    if _in_tracked_tree(path):
        return "the state directory is inside the code tree"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8"):
            pass
    except OSError as exc:
        return f"the call log cannot be opened: {type(exc).__name__}"
    return ""


def write_log(verb: str, target: str, outcome: str, chars: int, receipt: str = "") -> None:
    safe_target = re.sub(r"[^\w:.-]", "_", target) or "unknown"
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tail = f" receipt={receipt}" if receipt else ""
    line = f"{stamp} verb={verb} target={safe_target} outcome={outcome} chars={chars}{tail}\n"
    try:
        with log_path().open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError as exc:
        logger.warning("⚠️ grokbot relay log not written: %s", exc)


def live_cards(board: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Session id -> card for every session that holds a live PTY (an `external` card cannot take input)."""
    columns = board.get("columns") or {}
    cards: Dict[str, Dict[str, Any]] = {}
    for bucket in BOARD_BUCKETS:
        for card in columns.get(bucket) or []:
            if card.get("session_id") and card.get("alive") and card.get("kind") != "external":
                cards[str(card["session_id"])] = card
    return cards


def resolve_target(base_url: str, session: str) -> Tuple[Optional[str], Dict[str, Any], str]:
    """`(full id, its board card, "")` for a live session, or `(None, {}, reason)`.

    `chief_ops.py say` lets an unmatched id through to the endpoint; the relay does not, because a typo
    from a phone must not become a POST to a session that is not there.
    """
    try:
        board = launcher._request(base_url, "/api/board")
    except (OSError, ValueError):
        return None, {}, "board-unreadable"
    cards = live_cards(board)
    if session.lower() == CHIEF_ALIAS:
        # `sessions` hides the chief and the digest does not mark it, so the Bot has no listed way to learn its id.
        chief_sid = rails.find_chief_session(board.get("columns") or {})
        if chief_sid not in cards:
            return None, {}, "unresolvable-session"
        return chief_sid, cards[chief_sid], ""
    resolved, ambiguous = rails.resolve_session_id(session, {"claude_turn": list(cards.values())})
    if ambiguous is not None:
        return None, {}, "ambiguous-session"
    if resolved not in cards:
        return None, {}, "unresolvable-session"
    return resolved, cards[resolved], ""


def target_name(card: Dict[str, Any]) -> str:
    return str(card.get("label") or card.get("project") or "unknown")


def check_text(text: str) -> Optional[str]:
    """The `REFUSED` line for text the relay will not carry, else None."""
    if not text.strip():
        return "REFUSED reason=empty"
    family = refusals.secret_family(text)
    if family:
        return f"REFUSED reason=secret kind={family!r} -- nothing sent; the text looks like a credential"
    family = refusals.destructive_family(text)
    if family:
        return (f"REFUSED reason=destructive kind={family!r} -- nothing sent; this steer needs the owner "
                "in the launcher terminal")
    return None


def tagged(text: str) -> str:
    return f"{SENDER_TAG}\n{text}"


def refuse(verb: str, target: str, line: str, chars: int = 0) -> int:
    reason = re.search(r"reason=([\w-]+)", line)
    write_log(verb, target, f"refused-{reason.group(1) if reason else 'unknown'}", chars)
    print(line)
    return 1


def prepare_send(verb: str, args: argparse.Namespace, session: str) -> Tuple[Optional[int], str, str, str]:
    """Every refusal a text-carrying verb applies, in order, before anything is sent:
    `(None, text, full id, target name)` when the text may go, else `(exit code, "", "", "")`
    with the refusal already printed and logged."""
    state, _reason = switch.read_switch(args.base_url)
    if state != switch.ON:
        reason = "disabled" if state == switch.OFF else "unknown"
        return refuse(verb, "unresolved",
                      f"REFUSED reason={reason} -- nothing sent; the Grok Bot switch is not confirmed on"), "", "", ""
    problem = log_problem()
    if problem:
        print(f"REFUSED reason=log-unwritable -- nothing sent ({problem})")
        return 1, "", "", ""
    try:
        text = Path(args.file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return refuse(verb, "unresolved", f"REFUSED reason=unreadable-file -- {type(exc).__name__}"), "", "", ""
    refusal = check_text(text)
    if refusal:
        return refuse(verb, "unresolved", refusal, len(text)), "", "", ""
    sid, card, why = resolve_target(args.base_url, session)
    if sid is None:
        return refuse(verb, "unresolved", f"REFUSED reason={why} -- nothing sent", len(text)), "", "", ""
    return None, text, sid, target_name(card)


def cmd_send(args: argparse.Namespace) -> int:
    rc, text, sid, name = prepare_send("send", args, args.session)
    if rc is not None:
        return rc
    # The one and only POST: a resent steer can double-execute whatever it asked for.
    posted = launcher.post_session_input(args.base_url, sid, tagged(text))
    if posted["ok"]:
        note = f" reason={posted['reason']}" if posted.get("reason") else ""
        write_log("send", name, "sent", len(text))
        logger.info("ℹ️ grokbot relay sent %d chars to %s", len(text), name)
        print(f"SENT target={name} chars={len(text)}{note}")
        return 0
    if posted.get("http_status") is None:
        write_log("send", name, "unconfirmed", len(text))
        print(f"UNCONFIRMED target={name} chars={len(text)} reason=no-answer -- it may have landed")
        return 2
    write_log("send", name, "failed", len(text))
    print(f"FAILED target={name} chars={len(text)} reason=HTTP {posted['http_status']}")
    return 1


def cmd_ask(args: argparse.Namespace) -> int:
    """Pass the owner's request to the standing chief and say whether it arrived.

    Delivery is judged by `chief_ops.py say --verify`'s own check, so `ask` never prints DELIVERED on
    less evidence than the chief would accept; that check resends only after a transport failure whose
    steer the transcript proves absent, so a request is never typed twice.
    """
    rc, text, sid, name = prepare_send("ask", args, CHIEF_ALIAS)
    if rc is not None:
        return rc
    receipt = f"gb-{secrets.token_hex(4)}"
    verify_args = argparse.Namespace(base_url=args.base_url, sid=sid, timeout=args.timeout,
                                     poll_interval=args.poll_interval)
    code, line = commands.verify_delivery(verify_args, tagged(text), datetime.now(timezone.utc))
    verdict, _, rest = line.partition(" ")
    if code == 0:
        verdict = "DELIVERED" if verdict == "DELIVERED" else "UNKNOWN"
    elif verdict not in NOT_DELIVERED:
        verdict = "UNKNOWN"
    # The chief's line names the session id and counts the tagged text; the Bot sees neither.
    detail = " ".join(part for part in rest.split(" ") if not part.startswith(("sid=", "chars=")))
    write_log("ask", name, verdict.lower(), len(text), receipt)
    logger.info("ℹ️ grokbot relay ask %s to %s receipt=%s", verdict, name, receipt)
    print(f"{verdict} target={name} chars={len(text)} receipt={receipt} {detail}".rstrip())
    return 0 if verdict == "DELIVERED" else (1 if verdict == "STRANDED" else 2)


def cmd_skip(args: argparse.Namespace) -> int:
    problem = log_problem()
    if problem:
        print(f"REFUSED reason=log-unwritable -- nothing recorded ({problem})")
        return 1
    write_log("skip", "none", "no-relay", 0)
    print("SKIPPED recorded=no-relay")
    return 0


def cmd_read(args: argparse.Namespace) -> int:
    sid, card, why = resolve_target(args.base_url, args.session)
    if sid is None:
        return refuse("read", "unresolved", f"REFUSED reason={why}")
    name = target_name(card)
    try:
        result = launcher._request(args.base_url, f"/api/board/sessions/{sid}/exchange")
    except (OSError, ValueError) as exc:
        write_log("read", name, "unreachable", 0)
        print(f"UNREACHABLE target={name} reason={type(exc).__name__}")
        return 2
    if not result.get("available"):
        write_log("read", name, "unavailable", 0)
        print(f"UNAVAILABLE target={name} reason={result.get('reason')}")
        return 1
    assistant = result.get("assistant") or {}
    text, redacted = refusals.redact_secrets(str(assistant.get("text") or "")[-args.tail:])
    write_log("read", name, "read", len(text))
    print(f"TARGET={name}")
    print(f"TIMESTAMP={assistant.get('timestamp')}")
    print(f"REDACTED={redacted}")
    print(text)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default=launcher.DEFAULT_BASE_URL)
    sub = parser.add_subparsers(dest="command", required=True)
    send = sub.add_parser("send", help="deliver a file's text to a live session")
    send.add_argument("session")
    send.add_argument("--file", required=True)
    ask = sub.add_parser("ask", help="pass a file's text to the standing chief and confirm delivery")
    ask.add_argument("--file", required=True)
    ask.add_argument("--timeout", type=float, default=commands.DEFAULT_VERIFY_TIMEOUT)
    ask.add_argument("--poll-interval", type=float, default=steer_delivery.DEFAULT_VERIFY_POLL_INTERVAL)
    read = sub.add_parser("read", help="print a session's last reply")
    read.add_argument("session")
    read.add_argument("--tail", type=int, default=DEFAULT_TAIL_CHARS)
    sub.add_parser("skip", help="record that the owner's last turn held no request")
    args = parser.parse_args(argv)
    return {"send": cmd_send, "ask": cmd_ask, "read": cmd_read, "skip": cmd_skip}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
