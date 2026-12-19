"""Unit tests for skills/_lib/grokbot/audit.py: the relay audit of Grok Bot's transcript against the relay log.

The transcript replica, the relay log, the mailbox and the audit state all live in a temp folder, and the
switch is a stub, so the real app's data and the live chief's mailbox are never touched.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/grokbot/test_audit.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from chief import mailbox  # noqa: E402
from grokbot import audit, status  # noqa: E402
from grokbot import switch as grok_switch  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

tmp = Path(tempfile.mkdtemp(prefix="grokbot-audit-test-"))
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(tmp / "state")
os.environ["APPDATA"] = str(tmp / "appdata")
os.environ.pop("GROKBOT_TRANSCRIPT", None)

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
SECRET_TEXT = "please rebase the branch, my note says xyzzy-private"
ON = lambda: (grok_switch.ON, "")  # noqa: E731


def at(minutes_ago: float) -> datetime:
    return NOW - timedelta(minutes=minutes_ago)


def ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def write_replica(path: Path, turns, replies=(), preceding=None, extra=()) -> Path:
    entries = [{"kind": "message", "role": "user", "content": SECRET_TEXT, "timestampMs": ms(t)} for t in turns]
    entries += [{"kind": "send-message", "message": {"type": "text", "content": "ok"}, "timestampMs": ms(t)}
                for t in replies]
    entries += list(extra)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schemaVersion": 1, "value": {
        "entries": entries, "precedingTimestampMs": preceding}}), encoding="utf-8")
    return path


def write_log(path: Path, calls) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{t.isoformat(timespec='seconds')} verb={verb} target=chief outcome=delivered "
                            f"chars=10\n" for verb, t in calls), encoding="utf-8")
    return path


TRANSCRIPT = tmp / "t" / "replica.blob"
LOG = tmp / "t" / "grokbot-relay.log"


def reading(turns, calls, **kwargs):
    write_replica(TRANSCRIPT, turns, **kwargs)
    write_log(LOG, calls)
    return audit.run(now=NOW, switch=ON, transcript=lambda: TRANSCRIPT, log=LOG)


try:
    # --- ok: every turn followed by an ask -------------------------------------------------
    result = reading([at(60), at(30)], [("ask", at(59)), ("ask", at(28))], replies=[at(59)])
    check(result.verdict == audit.OK and audit.lines(result) == ["AUDIT=ok n=2 no_relay=0 pending=0"],
          f"every turn followed by an ask is ok (got {audit.lines(result)})")
    check(audit.EXIT[result.verdict] == 0, "ok exits 0")

    result = reading([at(60)], [("ask", at(60) - timedelta(seconds=30))])
    check(result.verdict == audit.OK, "an ask stamped a little before its turn (clock skew) still matches")

    # --- a miss is reported by time, never by text -----------------------------------------
    result = reading([at(120), at(60)], [("ask", at(119)), ("read", at(59))])
    out = audit.lines(result)
    check(result.verdict == audit.MISSES and out[0].startswith("AUDIT=misses n=1 turns=2")
          and out[1:] == [f"MISS at={audit.iso_z(at(60))}"], f"a turn with no ask is a miss with its time (got {out})")
    check(SECRET_TEXT not in "\n".join(out) and "xyzzy" not in "\n".join(out), "a miss line never carries the text")
    check(audit.EXIT[result.verdict] == 1, "misses exit 1")

    result = reading([at(60)], [("ask", at(60) + timedelta(minutes=6))])
    check(result.verdict == audit.MISSES, "an ask more than the match span after a turn does not cover it")

    result = reading([at(60), at(2)], [("ask", at(59))])
    check(result.verdict == audit.OK and result.pending == 1, "a turn younger than the match span is pending, not a miss")

    result = reading([at(60)], [("skip", at(59))])
    check(result.verdict == audit.OK and result.no_relay == 1 and "no_relay=1" in audit.lines(result)[0],
          "a turn followed by a skip counts as no_relay, not a miss")

    result = reading([at(60 * 30)], [])
    check(result.verdict == audit.OK and result.turns == 0, "a turn older than the window is not audited")

    write_replica(TRANSCRIPT, [at(60)])
    LOG.write_text("garbage line\n" + f"{at(59).isoformat()} verb=ask target=chief outcome=delivered chars=1\n",
                   encoding="utf-8")
    check(audit.run(now=NOW, switch=ON, transcript=lambda: TRANSCRIPT, log=LOG).verdict == audit.OK,
          "an unparseable log line is skipped")

    # --- unknown, never ok -----------------------------------------------------------------
    write_log(LOG, [])
    TRANSCRIPT.write_text("{not json", encoding="utf-8")
    result = audit.run(now=NOW, switch=ON, transcript=lambda: TRANSCRIPT, log=LOG)
    check(result.verdict == audit.UNKNOWN and audit.lines(result)[0].startswith("AUDIT=unknown reason=transcript"),
          f"an unreadable transcript is unknown (got {audit.lines(result)})")
    check(audit.EXIT[result.verdict] == 3, "unknown exits 3")
    write_replica(TRANSCRIPT, [at(60)])
    result = audit.run(now=NOW, switch=ON, transcript=lambda: TRANSCRIPT, log=tmp / "t" / "missing.log")
    check(result.verdict == audit.UNKNOWN and "relay log" in result.reason, "a missing relay log is unknown")
    result = reading([at(60)], [("ask", at(59))], preceding=ms(at(60 * 40)))
    check(result.verdict == audit.UNKNOWN and "reach back" in result.reason,
          "a replica that dropped entries inside the window is unknown")
    result = reading([at(60 * 30), at(60)], [("ask", at(59))], preceding=ms(at(60 * 40)))
    check(result.verdict == audit.OK, "a replica that still reaches past the window start is read")
    result = reading([at(60)], [("ask", at(59))], extra=[{"kind": "message", "role": "user", "timestampMs": "x"}])
    check(result.verdict == audit.UNKNOWN, "an owner turn with no readable time is unknown")
    result = audit.run(now=NOW, switch=lambda: (grok_switch.UNKNOWN, "launcher unreachable"),
                       transcript=lambda: TRANSCRIPT, log=LOG)
    check(result.verdict == audit.UNKNOWN, "an unreadable switch is unknown")
    result = audit.run(now=NOW, switch=lambda: (grok_switch.OFF, ""), transcript=lambda: TRANSCRIPT, log=LOG)
    check(result.verdict == audit.DISABLED and audit.lines(result) == ["AUDIT=disabled"],
          "the switch off reads disabled")

    # --- finding the replica in the app's folder -------------------------------------------
    def slice_file(name: str) -> Path:
        encoded = base64.b32encode(name.encode()).decode().rstrip("=").lower()
        return audit.persistence_dir() / f"{encoded}.blob"

    folder = audit.persistence_dir()
    folder.mkdir(parents=True)
    slice_file("sand.client.slice.ui-layout").write_text("{}", encoding="utf-8")
    try:
        audit.find_transcript()
        check(False, "no replica slice must be unknown")
    except audit.SourceError as exc:
        check("no Grok Bot transcript" in str(exc), "no replica slice is unknown")
    replica = slice_file("sand.client.slice.account.x.transcript.replicas.agent-1")
    write_replica(replica, [at(60)])
    check(audit.find_transcript() == replica, "the one replica slice is found by its decoded name")
    write_replica(slice_file("sand.client.slice.account.x.transcript.replicas.agent-2"), [])
    try:
        audit.find_transcript()
        check(False, "several replicas must be unknown")
    except audit.SourceError as exc:
        check("2 transcript replicas" in str(exc), "several replicas are unknown, not a guess")
    os.environ["GROKBOT_TRANSCRIPT"] = str(replica)
    check(audit.find_transcript() == replica, "GROKBOT_TRANSCRIPT picks the replica")
    os.environ.pop("GROKBOT_TRANSCRIPT")

    # --- one mailbox event per incident ----------------------------------------------------
    inbox = tmp / "inbox"
    state = tmp / "audit-state.json"

    def published():
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(inbox.glob("*.json"))]

    def pub(result, now=NOW):
        return audit.publish(result, now=now, state_file=state, inbox=inbox)

    miss = reading([at(120), at(60)], [("ask", at(119))])
    line = pub(miss)
    events = published()
    check(line.startswith("PUBLISHED=misses") and len(events) == 1 and events[0]["kind"] == "grokbot-audit"
          and events[0]["misses"] == [audit.iso_z(at(60))] and events[0]["turns"] == 2,
          f"a miss publishes one grokbot-audit event with its time (got {line}, {events})")
    check(SECRET_TEXT not in json.dumps(events), "the event never carries the owner's text")
    check(pub(miss) == "PUBLISHED=none" and len(published()) == 1, "the same miss on the next run publishes nothing")
    for path in inbox.glob("*.json"):
        path.unlink()  # the chief acked it
    check(pub(miss) == "PUBLISHED=none" and not published(), "an acked miss is not published again")
    more = reading([at(120), at(60), at(30)], [("ask", at(119))])
    pub(more)
    check(len(published()) == 1 and published()[0]["misses"] == [audit.iso_z(at(30))],
          "a new miss publishes a new event naming only the new time")

    for path in inbox.glob("*.json"):
        path.unlink()
    lost = audit.Audit(audit.UNKNOWN, "relay log unreadable (FileNotFoundError)")
    pub(lost)
    check(len(published()) == 1 and published()[0]["verdict"] == "unknown"
          and published()[0]["reason"] == lost.reason, "an unknown publishes one event with its reason")
    pub(lost)
    pub(audit.Audit(audit.UNKNOWN, "transcript unreadable (OSError)"))
    check(len(published()) == 1, "an unknown that persists, whatever its reason, is one incident")
    pub(audit.Audit(audit.OK, turns=3))
    pub(lost, now=NOW + timedelta(minutes=20))
    check(len(published()) == 2, "a readable run closes the unknown, and the next unknown is a new incident")
    check(pub(audit.Audit(audit.DISABLED)) == "PUBLISHED=none" and len(published()) == 2, "disabled publishes nothing")

    blocker = tmp / "blocker"
    blocker.write_text("x", encoding="utf-8")
    line = audit.publish(reading([at(60)], []), now=NOW, state_file=tmp / "s2.json", inbox=blocker / "inbox")
    check(line.startswith("PUBLISHED=unknown") and not (tmp / "s2.json").exists(),
          "an unwritable mailbox says so and marks nothing reported, so the next run retries")

    # --- the chief's inbox renders it -------------------------------------------------------
    rendered = mailbox.format_mailbox_batch(published(), [], 0, now=NOW)
    check("- grokbot audit unknown reason=relay log unreadable" in rendered,
          f"the inbox renders a grokbot-audit unknown event (got {rendered!r})")
    lines = mailbox._grokbot_audit_lines({"verdict": "misses", "misses": ["2026-12-19T11:00:00Z"], "turns": 2})
    check(lines == ["- grokbot audit misses n=1 turns=2", "  missed at: 2026-12-19T11:00:00Z"],
          f"a misses event renders its count and times (got {lines})")

    # --- the ensure Job runs it, and its verdict never changes the exit code ----------------
    out = io.StringIO()
    with mock.patch.object(audit, "run", return_value=audit.Audit(audit.MISSES, turns=1, misses=[at(60)])), \
            mock.patch.object(audit, "publish", return_value="PUBLISHED=misses id=abcd1234"), \
            contextlib.redirect_stdout(out):
        status._audit_and_publish()
    check(out.getvalue().splitlines() == ["AUDIT=misses n=1 turns=1 no_relay=0 pending=0",
                                          f"MISS at={audit.iso_z(at(60))}", "PUBLISHED=misses id=abcd1234"],
          f"ensure prints the audit and its publish line (got {out.getvalue()!r})")
    out = io.StringIO()
    with mock.patch.object(audit, "run", side_effect=RuntimeError("boom")), contextlib.redirect_stdout(out):
        status._audit_and_publish()
    check(out.getvalue().startswith("AUDIT=unknown reason=crashed"), "an audit crash is unknown, never silent")
finally:
    remove_dir(tmp)

_h.report_and_exit("test_grokbot_audit")
