"""Reach the app-launcher webapp over whichever scheme its port serves.

app-launcher can serve its webapp over HTTPS or plain HTTP. The chief only
knows the port, so the scheme in a base URL is a hint: `resolve` asks the port
itself, once per process, and every call after that uses the answer. An HTTP
request sent to a TLS listener comes back as a dropped connection, never an
HTTP answer, so a guessed scheme must never reach a caller as a traceback or as
"the launcher is down".

The probe is one plaintext `HEAD` on loopback: a reply starting `HTTP/` is a
plain HTTP server, and anything else (a TLS alert, a closed connection) is a
TLS listener. A plaintext probe always gets an answer from either kind, whereas
a TLS ClientHello can sit unanswered in a plain server still waiting for a
header line. Certificate checks are off only because the host is loopback,
which `request` asserts before anything is sent.

Same resolver and result vocabulary as app-launcher-lite's `lite_webapp.py`,
so one doctor and one report template read both.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Mapping, Optional, Tuple

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}

# The scheme here is a hint; `resolve` swaps in the one the port serves.
DEFAULT_BASE_URL = "https://127.0.0.1:8445"

# app-launcher tags each usage event and session open with where it came from (its
# docs/usage-origins.md); a caller with no browser says so with this header, else it is counted
# as `unknown`. These are the four values it accepts from a script; `owner` cannot be declared.
ORIGIN_HEADER = "X-Launcher-Origin"
CHIEF, LANE, JOB, TEST = "chief", "lane", "job", "test"
ORIGINS = (CHIEF, LANE, JOB, TEST)

# One process says what it is without its callers knowing: a hook that spawns a helper sets this
# for the child, a test sets it to `test`.
ORIGIN_ENV_VAR = "FLEET_LAUNCHER_ORIGIN"
# The launcher stamps these on a Job's child (a session id wins when both are set, as in send_file).
_JOB_ENV_VAR = "APP_LAUNCHER_JOB_ID"
_SESSION_ENV_VAR = "APP_LAUNCHER_SESSION_ID"

# Loopback answers in milliseconds; a port silent this long is treated as unknown, not as a scheme.
PROBE_TIMEOUT = 2.0
_PROBE = b"HEAD / HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n"

# (host, port) -> the scheme the port answered in, for this process's life.
# `forget` drops an entry the moment a call proves it wrong, so a serve-mode
# change is picked up by the next call instead of failing every later one.
_schemes: Dict[Tuple[str, int], str] = {}


class WrongSchemeError(urllib.error.URLError):
    """The port answered in the other protocol: the request was never handled as HTTP."""


def resolve_origin(default: str, env: Optional[Mapping[str, str]] = None) -> str:
    """The origin this process sends: a declared override, else `job` inside a launcher Job
    with no session of its own, else `default` (what the calling helper is).

    A Job's child runs the same helpers as the chief or a lane, so the environment outranks the
    helper's default: a scheduled run is a Job whichever script it reached the launcher through.
    """
    source = os.environ if env is None else env
    declared = str(source.get(ORIGIN_ENV_VAR) or "").strip().lower()
    if declared in ORIGINS:
        return declared
    if str(source.get(_JOB_ENV_VAR) or "").strip() and not str(source.get(_SESSION_ENV_VAR) or "").strip():
        return JOB
    return default


def _split(base_url: str) -> Tuple[urllib.parse.SplitResult, str, int]:
    parts = urllib.parse.urlsplit(base_url)
    host = (parts.hostname or "").lower()
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return parts, host, port


def is_loopback(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname
    return host is not None and host.lower() in LOOPBACK_HOSTS


def probe_scheme(host: str, port: int, timeout: float = PROBE_TIMEOUT) -> Optional[str]:
    """`"http"` or `"https"` for what `host:port` serves, or None when it stayed silent.

    A refused connection raises `URLError`, as the real request would: nothing is
    listening, and a second connect to learn that again costs Windows ~2 s.
    """
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except ConnectionRefusedError as exc:
        raise urllib.error.URLError(exc) from exc
    except OSError:
        return None
    with sock:
        try:
            sock.sendall(_PROBE)
            head = b""
            while len(head) < 5:
                chunk = sock.recv(5 - len(head))
                if not chunk:
                    break
                head += chunk
        except (ConnectionResetError, ConnectionAbortedError):
            return "https"
        except OSError:
            return None
    return "http" if head == b"HTTP/" else "https"


def resolve(base_url: str) -> str:
    """`base_url` with the scheme its loopback port actually serves.

    A non-loopback URL and a port that stays silent come back unchanged: the
    request then fails or succeeds on its own terms, reported by the caller as
    that state. A refused port raises `URLError`.
    """
    parts, host, port = _split(base_url)
    if host not in LOOPBACK_HOSTS or parts.scheme not in ("http", "https"):
        return base_url
    scheme = _schemes.get((host, port))
    if scheme is None:
        scheme = probe_scheme(parts.hostname or host, port)
        if scheme is None:
            return base_url
        _schemes[(host, port)] = scheme
    return parts._replace(scheme=scheme).geturl()


def forget(base_url: str) -> None:
    _, host, port = _split(base_url)
    _schemes.pop((host, port), None)


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    # security-exempt: a loopback call to the launcher, whose certificate names the tailnet host
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _open(url: str, method: str, data: Optional[bytes], timeout: float, origin: str) -> Any:
    headers = {ORIGIN_HEADER: origin}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310 -- loopback asserted by the caller
    context = _ssl_context() if url.startswith("https://") else None
    # security-exempt: loopback launcher URL, asserted loopback by the caller before this point
    with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:  # noqa: S310 -- loopback asserted by the caller
        raw = resp.read().decode("utf-8")
    return json.loads(raw) if raw else {}


def _handshake_failed(exc: BaseException) -> bool:
    """True when a TLS handshake failed: the request bytes were never sent."""
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    return isinstance(reason, ssl.SSLError)


def _dropped(exc: BaseException) -> bool:
    """A connection dropped with no HTTP answer: what a TLS listener does to plain HTTP."""
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    return isinstance(reason, (http.client.RemoteDisconnected, http.client.BadStatusLine,
                               ConnectionResetError, ConnectionAbortedError))


def _scheme(url: str) -> str:
    return urllib.parse.urlsplit(url).scheme


def request(base_url: str, path: str, method: str = "GET", body: Optional[dict] = None,
            timeout: float = 10.0, origin: str = CHIEF) -> Any:
    """One JSON call to the loopback webapp at `base_url`, over the scheme its port serves.

    When the port turns out to serve the other scheme (the launcher restarted in
    another serve mode), the scheme is probed again. A failed TLS handshake sent
    nothing, and a read has no side effect, so either is retried once over the
    new scheme. A write dropped over plain HTTP is never resent: it raises
    `WrongSchemeError` and the next call uses the new scheme. An HTTP status is
    the launcher answering, so it is raised as it is and never retried here.

    Every call carries `X-Launcher-Origin`: `origin` is what the calling helper is, and
    `resolve_origin` lets the environment override it.
    """
    if not is_loopback(base_url):
        raise ValueError(f"refusing a non-loopback launcher host {urllib.parse.urlsplit(base_url).hostname!r}")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    origin = resolve_origin(origin)
    first = resolve(base_url)
    try:
        return _open(first.rstrip("/") + path, method, data, timeout, origin)
    except urllib.error.HTTPError:
        raise
    except (OSError, http.client.HTTPException) as exc:
        if not (_handshake_failed(exc) or _dropped(exc)):
            raise
        forget(base_url)
        second = resolve(base_url)
        if _scheme(second) == _scheme(first):
            raise
        if method == "GET" or _handshake_failed(exc):
            return _open(second.rstrip("/") + path, method, data, timeout, origin)
        raise WrongSchemeError(
            f"the launcher now serves {_scheme(second)}; "
            f"{method} {path} was dropped over {_scheme(first)} and not resent"
        ) from exc
