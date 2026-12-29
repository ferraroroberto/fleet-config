"""`chief_ops.py email inbox | open | done`: the Inbox verbs against a faked launcher and folder-explorer.

One loopback server stands in for both: the launcher's `/api/email/status` and folder-explorer's
Inbox routes. The mail is fake (`example.invalid`). Nothing here reaches a live launcher, folder-explorer
or Outlook, and no case may find mail text in a log line.

Run: this repo's `.venv` Python on `tests/unit/chief_ops/test_mail_inbox.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import logging
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple

from _suite import _h, check, co  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

MESSAGE_ID = "a@example.invalid"
MAIL_ID = base64.urlsafe_b64encode(MESSAGE_ID.encode()).decode().rstrip("=")
SECRET = "the quarterly plan is in the second tab"
PNG = b"\x89PNG fake bytes \x00\x01"
LISTING = {"schema_version": 1, "state": "ok", "reason": None, "skipped_no_message_id": 1, "mails": [
    {"id": MAIL_ID, "message_id": MESSAGE_ID, "date": "2026-03-03T08:00:00+01:00", "sender": "ana@example.invalid",
     "subject": "Screenshot\nwith a break", "attachments": 1}]}
MAIL = {"schema_version": 1, "state": "ok", "reason": None, "mail": {
    "id": MAIL_ID, "message_id": MESSAGE_ID, "date": "2026-03-03T08:00:00+01:00", "sender": "ana@example.invalid",
    "recipients": "leo@example.invalid", "subject": "Screenshot", "body": SECRET, "body_truncated": False,
    "attachments": [{"n": 1, "name": "..\\..\\evil.png", "type": "image/png", "size": len(PNG), "inline": False}]}}
ARCHIVED = {"schema_version": 1, "verb": "apply", "outcome": "done", "code": None, "reason": None,
            "acknowledged": True, "confirmed": [MESSAGE_ID], "failed": [], "result": None}


class Fake:
    """The two services on one port; `routes` maps `(method, path)` to `(HTTP status, JSON or bytes)`."""

    def __init__(self) -> None:
        self.status: Dict[str, Any] = {}
        self.routes: Dict[Tuple[str, str], Tuple[int, Any]] = {}
        self.seen: List[Tuple[str, str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def do_HEAD(self) -> None:  # the launcher scheme probe
                self.send_response(200)
                self.end_headers()

            def _answer(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                path = self.path.split("?")[0]
                if path == "/api/email/status":
                    code, payload = 200, outer.status
                else:
                    outer.seen.append((method, self.path, body))
                    code, payload = outer.routes.get((method, path), (404, {"state": "not-found"}))
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/octet-stream" if isinstance(payload, bytes) else "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                self._answer("GET")

            def do_POST(self) -> None:
                self._answer("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.available()

    def available(self) -> None:
        self.status = {"enabled": True, "state": "available", "reason": "", "base_url": self.url}
        base = "/api/v1/mail/inbox"
        self.routes = {("GET", base): (200, LISTING), ("GET", f"{base}/{MAIL_ID}"): (200, MAIL),
                       ("GET", f"{base}/{MAIL_ID}/attachments/1"): (200, PNG),
                       ("POST", f"{base}/{MAIL_ID}/archive"): (200, ARCHIVED)}
        self.seen.clear()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def run(fake_url: str, *argv: str) -> Tuple[int, str, str]:
    """`(exit code, stdout, everything logged)` for `chief_ops email <argv>`."""
    out, logged = io.StringIO(), io.StringIO()
    handler = logging.StreamHandler(logged)
    root = logging.getLogger()
    before = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        with contextlib.redirect_stdout(out):
            try:
                code = co.main(["email", *argv, "--base-url", fake_url])
            except SystemExit as exc:
                code = int(exc.code or 0)
    finally:
        root.removeHandler(handler)
        root.setLevel(before)
    return code, out.getvalue(), logged.getvalue()


def read_cases(fake: Fake, root: Path) -> None:
    code, out, logged = run(fake.url, "inbox", "--limit", "5")
    lines = out.strip().splitlines()
    check(code == 0 and lines[0] == "EMAIL=ok count=1", "inbox: ok prints the count first")
    check(lines[1] == f"2026-03-03T08:00:00+01:00 | ana@example.invalid | Screenshot with a break | attachments=1 | id={MAIL_ID}",
          "inbox: one line per mail, subject folded onto one line, the id last")
    check(lines[2].startswith("EMAIL_SKIPPED=1"), "inbox: mails with no Message-ID are counted, not hidden")
    check(fake.seen[0][1] == "/api/v1/mail/inbox?limit=5", "inbox: the limit reaches the route")
    code, out, _ = run(fake.url, "inbox", "--limit", "0")
    check(code == 2 and out.startswith("EMAIL=refused"), "inbox: a limit out of range is refused")

    scratch = root / "scratch"
    code, out, logged = run(fake.url, "open", MAIL_ID, "--out", str(scratch))
    saved = sorted(p.name for p in scratch.iterdir())
    check(code == 0 and out.startswith(f"EMAIL=ok dir={scratch}"), "open: ok names the scratch folder")
    check(saved == ["1-evil.png", "mail.txt"], "open: the attachment name loses its path parts and sits in the folder")
    check((scratch / "1-evil.png").read_bytes() == PNG, "open: the attachment bytes are saved unchanged")
    text = (scratch / "mail.txt").read_text(encoding="utf-8")
    check(SECRET in text and "Subject: Screenshot" in text, "open: the text file holds the headers and the body")
    check(SECRET not in out, "open: the mail text is never printed, only where it is")
    check(not (root / "evil.png").exists(), "open: nothing is written outside the scratch folder")

    fake.routes[("GET", f"/api/v1/mail/inbox/{MAIL_ID}/attachments/1")] = (413, {"state": "too-large"})
    code, out, _ = run(fake.url, "open", MAIL_ID, "--out", str(root / "big"))
    check(code == 0 and "NOT_SAVED state=too-large" in out, "open: an attachment that is not served is reported, not hidden")
    check(SECRET not in logged and "example.invalid" not in logged, "logs: no verb logged any mail text, sender or subject")


def done_cases(fake: Fake) -> None:
    fake.available()
    code, out, logged = run(fake.url, "done", MAIL_ID)
    check(code == 0 and out.strip() == f"EMAIL_DONE={MAIL_ID}", "done: a confirmed archive prints EMAIL_DONE=<id>")
    check(fake.seen == [("POST", f"/api/v1/mail/inbox/{MAIL_ID}/archive", {"keep_copy": False})],
          "done: the default is a plain archive, one POST with keep_copy false")
    check("example.invalid" not in logged, "done: nothing identifying the mail is logged")

    fake.seen.clear()
    code, out, _ = run(fake.url, "done", MAIL_ID, "--keep-copy", "--folder-path", "mail-copies")
    check(code == 0 and fake.seen[0][2] == {"keep_copy": True, "folder_path": "mail-copies"} and out.strip().endswith("copy=kept"),
          "done: --keep-copy sends the copy folder")
    for argv, why in (((MAIL_ID, "--keep-copy"), "--keep-copy without a folder"),
                      ((MAIL_ID, "--folder-path", "x"), "a folder without --keep-copy"), (("",), "an empty id"),
                      (("../x",), "an id with path characters")):
        fake.seen.clear()
        code, out, _ = run(fake.url, "done", *argv)
        check(code == 2 and out.startswith("EMAIL=refused") and not fake.seen, f"done: {why} is refused before any request")
    fake.seen.clear()
    code, _, _ = run(fake.url, "done")
    check(code == 2 and not fake.seen, "done: no id at all is a usage error and nothing is sent")

    fake.routes[("POST", f"/api/v1/mail/inbox/{MAIL_ID}/archive")] = (200, {**ARCHIVED, "confirmed": []})
    code, out, _ = run(fake.url, "done", MAIL_ID)
    check(code == 1 and out.startswith("EMAIL_DONE=unknown"), "done: an answer that does not confirm the mail is unknown, not done")
    fake.routes[("POST", f"/api/v1/mail/inbox/{MAIL_ID}/archive")] = (404, {"outcome": "not-found", "code": "not_in_inbox", "reason": "gone"})
    code, out, _ = run(fake.url, "done", MAIL_ID)
    check(code == 1 and "EMAIL=failed state=not-found http=404 code=not_in_inbox reason=gone" == out.strip(),
          "done: a mail that is no longer in the Inbox is a named failure")
    fake.routes[("POST", f"/api/v1/mail/inbox/{MAIL_ID}/archive")] = (200, "not json".encode())
    code, out, _ = run(fake.url, "done", MAIL_ID)
    check(code == 1 and out.startswith("EMAIL_DONE=unknown"), "done: an unreadable 200 is unknown too")


def gate_cases(fake: Fake, root: Path) -> None:
    verbs = (("inbox",), ("open", MAIL_ID, "--out", str(root / "gated")), ("done", MAIL_ID))
    states = (
        ({"enabled": False, "state": "off", "reason": "", "base_url": fake.url}, "switch"),
        ({"enabled": True, "state": "unreachable", "reason": "Nothing answered at the address.", "base_url": fake.url},
         "folder-explorer is unreachable: Nothing answered at the address."),
        ({"enabled": True, "state": "not-set-up", "reason": "No email index.", "base_url": fake.url}, "folder-explorer is not-set-up: No email index."),
        ({"enabled": True, "state": "available", "reason": "", "base_url": "http://192.0.2.1:8453"}, "non-loopback"),
        ({"enabled": True, "state": "available", "reason": "", "base_url": ""}, "no folder-explorer address"),
    )
    for status, expect in states:
        for verb in verbs:
            fake.available()
            fake.status = status
            code, out, _ = run(fake.url, *verb)
            check(code == 1 and out.startswith("EMAIL=off reason=") and expect in out and not fake.seen,
                  f"gate: {verb[0]} says EMAIL=off for {expect[:40]!r} and calls no mail route")
    fake.available()
    port = fake.server.server_address[1]
    fake.close()
    code, out, _ = run(f"http://127.0.0.1:{port}", "inbox")
    check(code == 1 and out.startswith("EMAIL=off reason=the launcher's email status could not be read"),
          "gate: a launcher that does not answer is EMAIL=off with that reason")


def failure_cases(fake: Fake) -> None:
    fake.available()
    fake.routes[("GET", "/api/v1/mail/inbox")] = (503, {"state": "outlook-unavailable", "reason": "Open Outlook and call again."})
    code, out, _ = run(fake.url, "inbox")
    check(code == 1 and out.strip() == "EMAIL=failed state=outlook-unavailable http=503 reason=Open Outlook and call again.",
          "inbox: Outlook not running is its own named failure, never an empty list")
    fake.routes[("GET", "/api/v1/mail/inbox")] = (200, {"state": "ok", "mails": []})
    code, out, _ = run(fake.url, "inbox")
    check(code == 0 and out.strip() == "EMAIL=ok count=0", "inbox: an empty Inbox is ok with count 0")


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="mail_inbox_"))
    fake = Fake()
    try:
        read_cases(fake, root)
        done_cases(fake)
        failure_cases(fake)
        gate_cases(fake, root)
    finally:
        with contextlib.suppress(Exception):
            fake.close()
        remove_dir(root)
    _h.report_and_exit("test_mail_inbox")


if __name__ == "__main__":
    main()
