"""Unit tests for skills/_lib/grokbot/relay.py: send, read, the refusals and the call log.

Everything runs against a loopback fake launcher that records every POST, so no real session is
ever messaged. The hooks state directory points at a temp folder, and the code tree is snapshotted
before and after to prove the relay writes nothing beside the code.

Run: `<root>/fleet-config/.venv/Scripts/python.exe tests/unit/grokbot/test_relay.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from grokbot import refusals, relay  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

tmp = Path(tempfile.mkdtemp(prefix="grokbot-relay-test-"))
state = tmp / "state"
os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(state)

CHIEF, CHANNEL, WORKER, EXTERNAL, DEAD = ("c1" * 16, "d2" * 16, "e3" * 16, "f4" * 16, "a5" * 16)
CLONE_A, CLONE_B = "ab" + "0" * 30, "ab" + "1" * 30
BOARD = {"columns": {
    "claude_turn": [
        {"session_id": CHIEF, "alive": True, "kind": "pty", "label": "chief", "project": "fleet-config"},
        {"session_id": WORKER, "alive": True, "kind": "pty", "label": "", "project": "app-launcher"},
        {"session_id": CLONE_A, "alive": True, "kind": "pty", "label": "", "project": "app-one"},
        {"session_id": EXTERNAL, "alive": True, "kind": "external", "label": "", "project": "ghost"},
    ],
    "your_turn": [
        {"session_id": CHANNEL, "alive": True, "kind": "pty",
         "label": "telegram:owner", "project": "app-one"},
        {"session_id": CLONE_B, "alive": True, "kind": "pty", "label": "", "project": "app-one"},
        {"session_id": DEAD, "alive": False, "kind": "pty", "label": "", "project": "dead"},
    ],
}}
EXCHANGE = {"available": True, "source": "log", "assistant": {
    "timestamp": "2026-11-04T05:00:00Z",
    "text": "done; key is sk-" + "A" * 30 + " and the rest is fine"}}


class FakeLauncher:
    def __init__(self):
        self.posts = []
        self.board = BOARD
        self.exchange = EXCHANGE
        self.post_status = 200
        self.settings = {"settings": {"grokbot_enabled": True}}
        # The chief's transcript: None answers 404 (unreadable); `echo` appends each POST as a user turn.
        self.transcript = None
        self.echo = False
        self.drop_post = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, status, body):
                payload = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                if self.path == "/api/board":
                    self._reply(200, outer.board) if outer.board is not None else self.send_error(500)
                elif self.path == "/api/board/chief/settings":
                    self._reply(200, outer.settings) if outer.settings is not None else self.send_error(500)
                elif self.path.endswith("/exchange"):
                    self._reply(200, outer.exchange)
                elif self.path.endswith("/transcript") and outer.transcript is not None:
                    self._reply(200, {"available": True, "entries": outer.transcript})
                else:
                    self.send_error(404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.posts.append((self.path, body))
                if outer.drop_post:
                    # A reset after the request went out: the send may have landed.
                    self.connection.close()
                    return
                if outer.echo and outer.transcript is not None:
                    outer.transcript.append({"kind": "user", "text": body["data"]})
                self._reply(outer.post_status, {"ok": True})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def run(fake, *argv):
    """(exit code, stdout) of one relay.main call against the fake launcher."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = relay.main(["--base-url", fake.url, *argv])
    return code, out.getvalue()


def message(text, name="msg.txt"):
    path = tmp / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def tree_snapshot():
    roots = [REPO / "skills", REPO / "hooks", REPO / "docs", REPO / "tests"]
    return {str(p): (p.stat().st_mtime_ns, p.stat().st_size)
            for root in roots for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}


def log_lines():
    path = state / relay.LOG_NAME
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


fake = FakeLauncher()
before_tree = tree_snapshot()
try:
    # --- send: delivery, the tag, every kind of target -------------------------------------
    code, out = run(fake, "send", WORKER[:8], "--file", message("please rebase the branch onto main"))
    path, body = fake.posts[-1]
    check(code == 0 and out.startswith("SENT target=app-launcher chars=34"), "send delivers to a live session and reports SENT")
    check(path == f"/api/claude-code/sessions/{WORKER}/input" and body["submit"] is True,
          "send posts once to the resolved full session id, submitted")
    check(body["data"].startswith(relay.SENDER_TAG + "\n") and body["data"].endswith("rebase the branch onto main"),
          "the delivered text carries the sender tag, then the message unchanged")
    check(len(fake.posts) == 1, "exactly one POST per send")

    for sid, label in ((CHIEF, "chief"), (CHANNEL, "telegram:owner")):
        before = len(fake.posts)
        code, out = run(fake, "send", sid[:8], "--file", message("status please"))
        check(code == 0 and f"target={label}" in out and len(fake.posts) == before + 1,
              f"send reaches the {label} session")

    before = len(fake.posts)
    code, out = run(fake, "send", "chief", "--file", message("status please"))
    check(code == 0 and "target=chief" in out and len(fake.posts) == before + 1
          and fake.posts[-1][0] == f"/api/claude-code/sessions/{CHIEF}/input",
          "send accepts the word chief and posts to the standing chief's full id")
    check("verb=send target=chief outcome=sent" in "\n".join(log_lines()), "a send to chief is logged")
    check(run(fake, "send", "chief", "--file", message("git push --force origin main"))[1]
          .startswith("REFUSED reason=destructive"), "a destructive steer to chief is still refused")

    # --- send: refusals send nothing and say why -------------------------------------------
    def refused(text, reason, label, session=None):
        before = len(fake.posts)
        code, out = run(fake, "send", session or WORKER[:8], "--file", message(text))
        check(code == 1 and out.startswith(f"REFUSED reason={reason}") and len(fake.posts) == before,
              f"{label}: refused as {reason}, nothing sent")
        return out

    secret = "sk-" + "B" * 30
    out = refused(f"use this key {secret}", "secret", "an API key")
    check(secret not in out, "the refusal never echoes the matched text")
    refused("TELEGRAM " + "123456789:" + "x" * 35, "secret", "a Telegram bot token")
    refused("-----BEGIN OPENSSH PRIVATE KEY-----", "secret", "a private key block")
    refused('password: "hunter2hunter2"', "secret", "a credential assignment")
    refused("   \n", "empty", "an empty file")
    for steer, kind in (("git push --force origin main", "force-push"),
                        ("then git reset --hard HEAD~3", "discard work"),
                        ("discard the uncommitted changes", "discard work"),
                        ("delete the branch feat/x", "delete or adopt a branch"),
                        ("git branch -D old", "delete or adopt a branch"),
                        ("tear down the worktree", "tear down a worktree"),
                        ("git worktree remove ../x", "tear down a worktree")):
        out = refused(steer, "destructive", steer)
        check(kind in out and "owner" in out, f"the destructive refusal names {kind} and the owner terminal")
    fake.board = {"columns": {"claude_turn": [c for c in BOARD["columns"]["claude_turn"] if c["label"] != "chief"],
                              "your_turn": BOARD["columns"]["your_turn"]}}
    refused("hi", "unresolvable-session", "the word chief with no live chief", session="chief")
    fake.board = BOARD
    out = refused("hi", "unresolvable-session", "an unknown id", session="zzzzzzzz")
    refused("hi", "unresolvable-session", "an external card", session=EXTERNAL[:8])
    refused("hi", "unresolvable-session", "a dead session", session=DEAD[:8])
    out = refused("hi", "ambiguous-session", "a prefix naming two sessions", session="ab")
    check(CLONE_A not in out and CLONE_B not in out, "an ambiguous refusal does not print session ids")
    code, out = run(fake, "send", WORKER[:8], "--file", str(tmp / "missing.txt"))
    check(code == 1 and out.startswith("REFUSED reason=unreadable-file"), "a missing file is refused")
    fake.board = None
    refused("hi", "board-unreadable", "an unreadable board")
    fake.board = BOARD
    fake.post_status = 409
    before = len(fake.posts)
    code, out = run(fake, "send", WORKER[:8], "--file", message("hello"))
    check(code == 1 and out.startswith("FAILED") and len(fake.posts) == before + 1,
          "a launcher error is reported as FAILED, still a single POST")
    check(out.strip().endswith("reason=HTTP 409"), "a FAILED line carries the status, never the launcher's answer body")
    fake.post_status = 200

    # --- read ------------------------------------------------------------------------------
    code, out = run(fake, "read", CHIEF[:8])
    check(code == 0 and "TARGET=chief" in out and "the rest is fine" in out, "read prints the session's last reply")
    check("sk-" + "A" * 30 not in out and "[redacted]" in out and "REDACTED=1" in out,
          "read redacts credential-shaped text and counts it")
    code, out = run(fake, "read", CHIEF[:8], "--tail", "9")
    check(code == 0 and out.rstrip().endswith("is fine"), "--tail keeps only the last characters")
    fake.exchange = {"available": False, "reason": "no_exchange"}
    code, out = run(fake, "read", CHIEF[:8])
    check(code == 1 and out.startswith("UNAVAILABLE") and "no_exchange" in out, "an unavailable reply is its own state")
    fake.exchange = EXCHANGE
    code, out = run(fake, "read", "zzzzzzzz")
    check(code == 1 and "unresolvable-session" in out, "read refuses a session that is not live")

    # --- ask: always the chief, one verdict line, a receipt ----------------------------------
    real_backoff = relay.launcher.RECOVERY_BACKOFF
    relay.launcher.RECOVERY_BACKOFF = (0.0, 0.0, 0.0)

    def ask(text, *extra):
        return run(fake, "ask", "--file", message(text), "--timeout", "0.2", "--poll-interval", "0.05", *extra)

    def receipt_of(out):
        found = [part.split("=", 1)[1] for part in out.split() if part.startswith("receipt=")]
        return found[0] if found else ""

    fake.transcript, fake.echo = [], True
    before = len(fake.posts)
    code, out = ask("what is running right now")
    path, body = fake.posts[-1]
    check(code == 0 and out.startswith("DELIVERED target=chief chars=25 receipt=gb-")
          and len(out.strip().splitlines()) == 1, "ask reports DELIVERED on one line with a receipt when the chief has it")
    check(path == f"/api/claude-code/sessions/{CHIEF}/input" and len(fake.posts) == before + 1
          and body["data"] == relay.tagged("what is running right now"),
          "ask posts once to the standing chief, under the sender tag")
    check(CHIEF not in out and CHIEF[:8] not in out, "the ask verdict line prints no session id")
    delivered_receipt = receipt_of(out)
    check(f"verb=ask target=chief outcome=delivered chars=25 receipt={delivered_receipt}" in "\n".join(log_lines()),
          "the log records the ask with its receipt")
    check(receipt_of(ask("again please")[1]) not in ("", delivered_receipt), "every ask gets its own receipt")

    fake.echo = False
    fake.board = {"columns": {**BOARD["columns"], "claude_turn": [
        {**card, "status": "working"} if card["session_id"] == CHIEF else card
        for card in BOARD["columns"]["claude_turn"]]}}
    code, out = ask("status please")
    check(code == 2 and out.startswith("PENDING target=chief") and "receipt=gb-" in out,
          "a busy chief with no copy in its transcript is PENDING, not delivered")
    fake.board = BOARD

    fake.post_status = 502
    code, out = ask("status please")
    check(code == 1 and out.startswith("STRANDED target=chief") and "receipt=gb-" in out,
          "a launcher that says the input was never ingested is STRANDED")
    fake.post_status = 200

    fake.transcript, fake.drop_post = None, True
    before = len(fake.posts)
    code, out = ask("status please")
    check(code == 2 and out.startswith("UNKNOWN target=chief") and len(fake.posts) == before + 1,
          "a transport failure with an unreadable transcript is UNKNOWN and never resent")
    fake.drop_post = False
    check("outcome=unknown" in log_lines()[-1] and "outcome=stranded" in log_lines()[-2]
          and "outcome=pending" in log_lines()[-3], "each ask verdict is logged by outcome")

    before = len(fake.posts)
    code, out = ask("git push --force origin main")
    check(code == 1 and out.startswith("REFUSED reason=destructive") and len(fake.posts) == before
          and "verb=ask target=unresolved outcome=refused-destructive" in log_lines()[-1],
          "ask refuses a destructive steer like send, posting nothing")
    fake.settings = {"settings": {"grokbot_enabled": False}}
    code, out = ask("status please")
    check(code == 1 and out.startswith("REFUSED reason=disabled") and len(fake.posts) == before,
          "ask honours the Grok Bot switch")
    fake.settings = {"settings": {"grokbot_enabled": True}}
    relay.launcher.RECOVERY_BACKOFF = real_backoff

    # --- skip: logs a no-relay line and sends nothing -----------------------------------------
    before = len(fake.posts)
    code, out = run(fake, "skip")
    check(code == 0 and out.strip() == "SKIPPED recorded=no-relay" and len(fake.posts) == before
          and log_lines()[-1].endswith("verb=skip target=none outcome=no-relay chars=0"),
          "skip records a no-relay line and posts nothing")

    # --- the log ---------------------------------------------------------------------------
    lines = log_lines()
    check(len(lines) > 20 and all(" verb=" in line and " outcome=" in line and " chars=" in line for line in lines),
          "every call appends one line with verb, outcome and chars")
    joined = "\n".join(lines)
    check("rebase the branch" not in joined and secret not in joined and "sk-" not in joined,
          "the log holds no message body")
    check(not any(sid in joined for sid in (WORKER, CHIEF, CHANNEL, CLONE_A)) and WORKER[:8] not in joined,
          "the log holds no session id")
    check("verb=send target=chief outcome=sent" in joined and "outcome=refused-secret" in joined
          and "outcome=refused-destructive" in joined, "sends and refusals are both logged by outcome")

    # --- the log lives outside the code tree, and nothing else is written ------------------
    check(relay.log_path().parent == state and not relay._inside(relay.log_path(), REPO),
          "the log path is under the state directory, outside the repo")
    check(tree_snapshot() == before_tree, "no file in the code tree changed or appeared during the run")
    os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(REPO / "skills" / "_lib" / "grokbot")
    before = len(fake.posts)
    code, out = run(fake, "send", WORKER[:8], "--file", message("hello"))
    check(code == 1 and out.startswith("REFUSED reason=log-unwritable") and len(fake.posts) == before,
          "a state directory inside the code tree refuses the send")
    # The live state dir is a junction into the repo's gitignored hooks/state: it must be accepted when it
    # resolves inside a repo, refused when git would track it (the case Grok Bot hit from the primary checkout).
    fake_repo = tmp / "fake-repo"
    subprocess.run(["git", "init", "-q", str(fake_repo)], check=True, capture_output=True)
    (fake_repo / ".gitignore").write_text("hooks/state/\n", encoding="utf-8")
    (fake_repo / "hooks" / "state").mkdir(parents=True)
    (fake_repo / "src").mkdir()
    real_repo = relay.REPO
    relay.REPO = fake_repo
    junction = tmp / "dot-claude-hooks-state"
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(fake_repo / "hooks" / "state")],
                       check=True, capture_output=True)
    else:
        junction.symlink_to(fake_repo / "hooks" / "state", target_is_directory=True)
    for env_dir, want_ok, label in ((junction, True, "a state dir that resolves into the repo's gitignored hooks/state"),
                                    (fake_repo / "hooks" / "state", True, "the gitignored hooks/state reached directly"),
                                    (fake_repo / "src", False, "a tracked code folder inside the repo")):
        os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(env_dir)
        problem = relay.log_problem()
        check((problem == "") == want_ok and (want_ok or "inside the code tree" in problem),
              f"log_problem {'accepts' if want_ok else 'refuses'} {label}")
    relay.REPO = real_repo
    os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(state)

    blocker = tmp / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(blocker / "sub")
    code, out = run(fake, "send", WORKER[:8], "--file", message("hello"))
    check(code == 1 and out.startswith("REFUSED reason=log-unwritable") and len(fake.posts) == before,
          "an unwritable log refuses the send: no unaudited steer")
    check("blocker" not in out, "the refusal names the error type, never the log path")
    os.environ["CLAUDE_HOOKS_STATE_DIR"] = str(state)

    # --- a direct run works (the script puts skills/_lib on its own path) ------------------
    proc = subprocess.run(
        [sys.executable, str(REPO / "skills" / "_lib" / "grokbot" / "relay.py"), "--base-url", fake.url,
         "read", CHIEF[:8]],
        capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, check=False,
    )
    check(proc.returncode == 0 and "TARGET=chief" in proc.stdout, "relay.py runs directly as a script")

    # --- the app-launcher switch: only a confirmed on lets a send through ------------------
    for label, settings, reason in (
        ("off", {"settings": {"grokbot_enabled": False}}, "disabled"),
        ("missing", {"settings": {}}, "unknown"),
        ("non-boolean", {"settings": {"grokbot_enabled": "yes"}}, "unknown"),
        ("unreachable", None, "unknown"),
    ):
        fake.settings = settings
        before = len(fake.posts)
        code, out = run(fake, "send", WORKER[:8], "--file", message("rebase please"))
        check(code == 1 and out.startswith(f"REFUSED reason={reason}") and len(fake.posts) == before,
              f"send with the switch {label} is refused as {reason} and posts nothing")
    code, out = run(fake, "read", CHIEF[:8])
    check(code == 0 and "TARGET=chief" in out, "reads stay allowed while the switch is not on")
    fake.settings = {"settings": {"grokbot_enabled": True}}
    code, out = run(fake, "send", WORKER[:8], "--file", message("rebase please"))
    check(code == 0 and out.startswith("SENT"), "send works again the moment the switch is on")

    # --- the pure checks -------------------------------------------------------------------
    check(refusals.destructive_family("please run the tests and report back") is None
          and refusals.secret_family("rebase onto main, then run the gate") is None,
          "ordinary steers pass both checks")
finally:
    fake.close()
    remove_dir(tmp)

_h.report_and_exit("test_grokbot_relay")
