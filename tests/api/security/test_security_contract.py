"""Remote-control security contract: this repo's redirect, replay and ticket behaviour.

The repo serves no HTTP route and no WebSocket, so only the outbound side applies: the vendored
`src/safe_outbound.fetch` is the one path a fetched URL is meant to take, and the redirect check
drives it. Run it with `python -m pytest tests/api/security` from the repo root (the acceptance run's
standalone dispatch skips it, because it imports pytest; the security ratchet reads this file
without collecting it). Contract: docs/ratchets/safety/security-ratchet.md ("Safe remote control"); the checks:
the `fleet_ratchets.security_contract` helper.
"""

from __future__ import annotations

from fleet_ratchets.security_contract import assert_redirect_to_metadata_refused

from src.safe_outbound import OutboundRefused, fetch


def test_a_redirect_to_the_metadata_address_is_refused() -> None:
    # Loopback is allowed for the first hop only: the contract's redirecting server is the test's own.
    assert_redirect_to_metadata_refused(lambda url: fetch(url, allow_loopback=True), refused=OutboundRefused)


# security-contract-exempt: replay: the repo receives no webhook; it serves no HTTP route, and src.webhook_replay has no caller here
# security-contract-exempt: ticket: the repo opens no WebSocket and mints no ticket; it serves no socket route
