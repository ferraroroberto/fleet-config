"""`chief_ops.py email inbox | open | done`: the owner's Outlook Inbox, through folder-explorer.

folder-explorer owns every Outlook read on this PC and serves it over its service API
(`docs/service-api.md` there, the Inbox routes). This module is only an HTTP client for those
routes: no Outlook code, no subprocess, stdlib only. The Inbox is the whole scope: no search of
the archive, no sending, drafting or replying.

Every verb first reads the launcher's `GET /api/email/status` (the Settings switch plus a live
probe of folder-explorer) and goes on only when it says `available`. Anything else prints
`EMAIL=off reason=...` and exits 1, so a switch that is off, a launcher that does not answer and
folder-explorer being down are each one named condition, never an empty list.

Mail text is the owner's private data. It goes to stdout (the chief's own chat) and into a local
scratch folder, never into a log line: this module logs counts and states only.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import logging
import re
import ssl
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fleet_core import runtime_files

from . import launcher

LOGGER = logging.getLogger("chief_mail_inbox")

# Outlook answers through a child process behind folder-explorer's one-call lock: a read takes
# seconds, an archive that copies a mail and its attachments longer.
READ_TIMEOUT = 60.0
ARCHIVE_TIMEOUT = 180.0
# folder-explorer's own cap on one attachment; a larger one is refused there, never fetched here.
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
DEFAULT_LIMIT = 30
# The id is an unpadded URL-safe base64 Message-ID: nothing else may reach a request path.
_ID = re.compile(r"[A-Za-z0-9_-]+")
_REASON_CHARS = 200


class MailError(Exception):
    """One refusal line (`EMAIL=<word> ...`) and the exit code that goes with it."""

    def __init__(self, line: str, code: int = 1) -> None:
        super().__init__(line)
        self.line = line
        self.code = code


def one_line(text: Any, limit: int = _REASON_CHARS) -> str:
    """`text` on one line, cut to `limit`: a free-text field never breaks the one-line result contract."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "\u2026"


def _tls() -> ssl.SSLContext:
    """folder-explorer's service API is https with a certificate for the tailnet name, so a loopback
    caller does not verify it (`assert_loopback` runs before anything is sent)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    # security-exempt: loopback only: assert_loopback runs before anything is sent
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _call(url: str, method: str = "GET", body: Optional[dict] = None, timeout: float = READ_TIMEOUT) -> Tuple[int, str, bytes]:
    """`(HTTP status, content type, body bytes)`; an HTTP error status is an answer, not an exception."""
    launcher.assert_loopback(url)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310 -- loopback asserted above
    context = _tls() if url.startswith("https://") else None
    try:
        # security-exempt: loopback mail-inbox URL, asserted loopback above
        with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:  # noqa: S310 -- loopback asserted above
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


def _json(raw: bytes) -> Dict[str, Any]:
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return doc if isinstance(doc, dict) else {}


def gate(base_url: str) -> str:
    """folder-explorer's base URL when the launcher says email is available; else `MailError` (`EMAIL=off`)."""
    try:
        status = launcher._request(base_url, "/api/email/status", timeout=launcher.REQUEST_TIMEOUT)
    except (OSError, ValueError) as exc:
        LOGGER.info("ℹ️ email status not read: %s", type(exc).__name__)
        raise MailError(f"EMAIL=off reason=the launcher's email status could not be read ({type(exc).__name__})")
    if not isinstance(status, dict) or status.get("enabled") is not True:
        raise MailError("EMAIL=off reason=the 'Email through folder-explorer' switch in Settings is off")
    state = status.get("state")
    if state != "available":
        detail = one_line(status.get("reason") or "") or "no reason given"
        raise MailError(f"EMAIL=off reason=folder-explorer is {one_line(state, 40) or 'unknown'}: {detail}")
    url = status.get("base_url")
    if not isinstance(url, str) or not url:
        raise MailError("EMAIL=off reason=the launcher gave no folder-explorer address")
    try:
        launcher.assert_loopback(url)
    except ValueError as exc:
        raise MailError(f"EMAIL=off reason={one_line(exc)}")
    return url.rstrip("/")


def _mail_id(raw: str) -> str:
    """`raw` when it is a plausible mail id, else a refusal: `done` and `open` never run without one."""
    value = (raw or "").strip()
    if not value or _ID.fullmatch(value) is None:
        raise MailError("EMAIL=refused reason=a mail id is required (the id column of `email inbox`)", 2)
    return value


def _failed(status: int, doc: Dict[str, Any]) -> MailError:
    """One `EMAIL=failed` line for a route that did not answer `ok`: its state or outcome, its code, its reason."""
    word = doc.get("state") or doc.get("outcome") or f"http-{status}"
    parts = [f"EMAIL=failed state={one_line(word, 40)} http={status}"]
    if doc.get("code"):
        parts.append(f"code={one_line(doc['code'], 60)}")
    if doc.get("reason"):
        parts.append(f"reason={one_line(doc['reason'])}")
    return MailError(" ".join(parts))


def _read(url: str, timeout: float = READ_TIMEOUT) -> Dict[str, Any]:
    """One GET that must answer `state: ok`; the parsed envelope."""
    try:
        status, _, raw = _call(url, timeout=timeout)
    except (OSError, ValueError) as exc:
        raise MailError(f"EMAIL=failed state=no-answer reason={type(exc).__name__}")
    doc = _json(raw)
    if status != 200 or doc.get("state") != "ok":
        raise _failed(status, doc)
    return doc


def list_inbox(base: str, limit: int) -> List[str]:
    """`EMAIL=ok count=N` then one line per mail, newest first."""
    doc = _read(f"{base}/api/v1/mail/inbox?limit={limit}")
    mails = [m for m in doc.get("mails") or [] if isinstance(m, dict)]
    lines = [f"EMAIL=ok count={len(mails)}"]
    for mail in mails:
        lines.append(" | ".join([
            one_line(mail.get("date", "?"), 40),
            one_line(mail.get("sender", "?"), 80),
            one_line(mail.get("subject", ""), 120),
            f"attachments={int(mail.get('attachments') or 0)}",
            f"id={mail.get('id', '?')}",
        ]))
    skipped = int(doc.get("skipped_no_message_id") or 0)
    if skipped:
        lines.append(f"EMAIL_SKIPPED={skipped} reason=no Message-ID, so no id to name them by")
    return lines


def _safe_name(name: Any, n: int) -> str:
    """`<n>-<name>` with every path part, control character and reserved character removed."""
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(str(name or "attachment").replace("\\", "/")).name).strip(" .")
    return f"{n}-{base or 'attachment'}"[:120]


def open_mail(base: str, mail_id: str, out: Optional[Path]) -> List[str]:
    """Write the mail's text and attachments to a scratch folder; print where, never the text."""
    doc = _read(f"{base}/api/v1/mail/inbox/{urllib.parse.quote(mail_id, safe='')}")
    mail = doc.get("mail")
    if not isinstance(mail, dict):
        raise MailError("EMAIL=failed state=unreadable reason=folder-explorer answered ok with no mail")
    folder = runtime_files.make_dirs(out, parents=True, exist_ok=True) if out else Path(tempfile.mkdtemp(prefix="chief-mail-"))
    text = "\n".join([
        f"From: {mail.get('sender', '')}",
        f"To: {mail.get('recipients', '')}",
        f"Date: {mail.get('date', '')}",
        f"Subject: {mail.get('subject', '')}",
        "",
        str(mail.get("body") or ""),
        "[body cut at 20,000 characters]" if mail.get("body_truncated") else "",
    ])
    runtime_files.save_text(folder / "mail.txt", text, encoding="utf-8")
    lines = [f"EMAIL=ok dir={folder}", f"text={folder / 'mail.txt'}"]
    attachments = [a for a in mail.get("attachments") or [] if isinstance(a, dict)]
    for att in attachments:
        n = int(att.get("n") or 0)
        label = f"attachment {n}: type={one_line(att.get('type', '?'), 60)} size={att.get('size')}"
        if att.get("inline"):
            label += " inline"
        status, _, raw = _fetch_attachment(base, mail_id, n)
        if status != 200 or len(raw) > MAX_ATTACHMENT_BYTES:
            lines.append(f"{label} NOT_SAVED state={_json(raw).get('state') or f'http-{status}'}")
            continue
        path = folder / _safe_name(att.get("name"), n)
        runtime_files.save_bytes(path, raw)
        lines.append(f"{label} path={path}")
    LOGGER.info("ℹ️ opened one inbox mail: %d attachment(s)", len(attachments))
    return lines


def _fetch_attachment(base: str, mail_id: str, n: int) -> Tuple[int, str, bytes]:
    url = f"{base}/api/v1/mail/inbox/{urllib.parse.quote(mail_id, safe='')}/attachments/{n}"
    try:
        return _call(url)
    except (OSError, ValueError):
        return 0, "", b""


def _message_id(mail_id: str) -> Optional[str]:
    """The Internet Message-ID an id names (unpadded URL-safe base64), or None when it is not one."""
    try:
        return base64.urlsafe_b64decode(mail_id + "=" * (-len(mail_id) % 4)).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None


def archive(base: str, mail_id: str, keep_copy: bool, folder_path: str) -> List[str]:
    """Archive one mail; `EMAIL_DONE=<id>` only when folder-explorer confirms that mail.

    A write that got no answer, or an answer that does not name the mail as confirmed, is
    `unknown`: the mail may or may not have moved, so the next step is to list the Inbox
    again, never to assume either way and never to resend blindly.
    """
    body: Dict[str, Any] = {"keep_copy": keep_copy}
    if keep_copy:
        body["folder_path"] = folder_path
    url = f"{base}/api/v1/mail/inbox/{urllib.parse.quote(mail_id, safe='')}/archive"
    try:
        status, _, raw = _call(url, "POST", body, ARCHIVE_TIMEOUT)
    except (OSError, ValueError) as exc:
        raise MailError(f"EMAIL_DONE=unknown reason=no answer ({type(exc).__name__}); list the Inbox again before retrying")
    doc = _json(raw)
    confirmed = doc.get("confirmed") if isinstance(doc.get("confirmed"), list) else []
    wanted = _message_id(mail_id)
    if status == 200 and doc.get("outcome") == "done" and wanted is not None and wanted in confirmed:
        LOGGER.info("ℹ️ archived one inbox mail (keep_copy=%s)", keep_copy)
        return [f"EMAIL_DONE={mail_id}" + (" copy=kept" if keep_copy else "")]
    if doc.get("acknowledged") is False or status == 200:
        raise MailError(f"EMAIL_DONE=unknown reason=the answer did not confirm this mail (outcome={one_line(doc.get('outcome', '?'), 40)}); list the Inbox again before retrying")
    raise _failed(status, doc)


def _run(args: argparse.Namespace, action) -> int:
    """Gate, run `action(base)`, print its lines; a `MailError` prints its own line and exits non-zero."""
    try:
        lines = action(gate(args.base_url))
    except MailError as exc:
        print(exc.line)
        return exc.code
    for line in lines:
        print(line)
    return 0


def cmd_email_inbox(args: argparse.Namespace) -> int:
    if not 1 <= args.limit <= 200:
        print("EMAIL=refused reason=--limit is 1 to 200")
        return 2
    return _run(args, lambda base: list_inbox(base, args.limit))


def cmd_email_open(args: argparse.Namespace) -> int:
    def action(base: str) -> List[str]:
        return open_mail(base, _mail_id(args.id), Path(args.out) if args.out else None)
    return _run(args, action)


def cmd_email_done(args: argparse.Namespace) -> int:
    def action(base: str) -> List[str]:
        mail_id = _mail_id(args.id)
        if args.keep_copy and not args.folder_path:
            raise MailError("EMAIL=refused reason=--keep-copy needs --folder-path, the folder the copy is saved in", 2)
        if args.folder_path and not args.keep_copy:
            raise MailError("EMAIL=refused reason=--folder-path only goes with --keep-copy", 2)
        return archive(base, mail_id, args.keep_copy, args.folder_path or "")
    return _run(args, action)


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Mount `email inbox | open | done` on the `chief_ops.py` parser."""
    group = sub.add_parser("email", help="the owner's Outlook Inbox through folder-explorer: list, open, archive")
    acts = group.add_subparsers(dest="email_action", required=True)

    ib = acts.add_parser("inbox", help="one line per Inbox mail, newest first")
    ib.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="how many mails, 1 to 200")
    ib.add_argument("--base-url", default=launcher.DEFAULT_BASE_URL)
    ib.set_defaults(func=cmd_email_inbox)

    op = acts.add_parser("open", help="write one mail's text and attachments to a scratch folder; prints the paths")
    op.add_argument("id", help="the id column of `email inbox`")
    op.add_argument("--out", default=None, help="scratch folder (default: a new temp folder)")
    op.add_argument("--base-url", default=launcher.DEFAULT_BASE_URL)
    op.set_defaults(func=cmd_email_open)

    dn = acts.add_parser("done", help="archive one Inbox mail; only on the owner's explicit ask for that mail")
    dn.add_argument("id", help="the id column of `email inbox`")
    dn.add_argument("--keep-copy", action="store_true", help="save a copy of the mail before it moves (needs --folder-path)")
    dn.add_argument("--folder-path", default=None, help="where the copy is saved; folder-explorer refuses a folder outside its email folders")
    dn.add_argument("--base-url", default=launcher.DEFAULT_BASE_URL)
    dn.set_defaults(func=cmd_email_done)
