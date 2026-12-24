# Tailnet-cert conformance (design-sync step 1b)

Loaded on demand from the `/design-sync` skill (`SKILL.md`, step 1b), which keeps the `detect` command and when to run it. Step numbers refer to that file.

It prints `CERT_DRIFT=yes|no`, `REASON=...`, and the `TAILNET` / `SELF_SIGNED` /
`TS_CERT` evidence (`file:line`, or `-`). The verdict is a fixed truth table over
three signals — real tailnet-exposure evidence (a `*.ts.net` URL, a `tailscale
serve`/`funnel` invocation, or a tailnet CGNAT IP) in `README.md`/`CLAUDE.md`/`docs/**`
(a bare prose mention of the word "tailscale" alone does NOT qualify —
fleet-config#418), a `gen_ssl_cert.py`-style provisioner or `/install-ca` route,
and the absence of a `gen_tailscale_cert.py`-style provisioner — so it is
deterministic, not a judgment call. A repo that has triaged and disproved a
finding can declare a durable `[cert]` opt-out in its own `.fleet.toml`
(`architecture/README.md`); that always reports `CERT_DRIFT=no`, so a
finding already triaged and disproved is not reported again. `CERT_DRIFT=no` →
note "cert: ok" for the final report and move on.

On `CERT_DRIFT=yes`, report it on the `cert:` line with the evidence below; no
issue is filed.

**Evidence to print:**

- tailnet signal: `<file:line>`
- self-signed provisioner: `<file:line | file>`
- tailscale-cert provisioner: absent

**Standard:** canonical decision record `ferraroroberto/project-scaffolding#89`. Reference impl: `ferraroroberto/grocery-shopping-automation` — `scripts/gen_tailscale_cert.py` (`--check` auto-renew) + `webapp.bat` wire-up.
