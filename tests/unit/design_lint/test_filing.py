"""Unit tests for design_lint's `filing` section: what `/design-sync` files once a repo's gate blocks it (fleet-config#2427).

Run it with this repo's `.venv` interpreter (also invoked by tests/run_acceptance.py).

Every repo here is a throwaway: a synthetic scaffold with two versions of each
component file, and a synthetic app beside it.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import subprocess
from pathlib import Path

from _suite import _h, check  # noqa: E402

# isort: split
import design_lint as dl  # noqa: E402
from throwaway_dir import throwaway_dir  # noqa: E402

REF = "app/webapp/static/_vendored"
ENABLED = "[design_lint_ratchet]\nenabled = true\n"
UX_APP = "# App\n\n## UX surface\n\n- design spec applies: yes\n"
UX_PAGE = "# Site\n\n## UX surface\n\n- design spec applies: web-page\n"
BASELINE = ".ratchets/design-lint.json"
SPEC = "---\ncolors:\n  canvas: '#ffffff'\n---\n"


def _git(path: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(path), "-c", f"core.hooksPath={path / 'no-hooks'}", "-c", "user.name=t",
                    "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args], check=True, capture_output=True)


def _write(root: Path, files: dict[str, str | None]) -> None:
    for name, body in files.items():
        path = root / name
        if body is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body.encode("utf-8"))


def _commit(root: Path, files: dict[str, str | None]) -> None:
    _write(root, files)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "c")


def _repo(prefix: str, *commits: dict[str, str | None]) -> Path:
    root = Path(throwaway_dir(prefix))
    _git(root, "init", "-q")
    for files in commits:
        _commit(root, files)
    return root


def _symbol(sid: str, body: str) -> str:
    return f'<symbol id="{sid}"><path d="{body}"/></symbol>\n'


# ---- the scaffold: every file has an old and a current version ----

OLD = {f"{REF}/{name}": ".v1{}\n" for name in
       ("behind/a.css", "crlf/a.css", "edited/a.css", "deleted/a.css", "fork/a.css", "never/a.css", "never/b.css")}
OLD[f"{REF}/icons/icons-sprite.html"] = _symbol("a", "M1") + _symbol("b", "M2")
NEW = {name: ".v2{}\n" for name in OLD}
NEW[f"{REF}/icons/icons-sprite.html"] = _symbol("a", "M9") + _symbol("b", "M2")
scaffold = _repo("dlf-scaf-", OLD, NEW)

# ---- the app: one copy of each kind ----

APP = {
    "app/webapp/static/index.html": "<!doctype html><html><head></head><body></body></html>\n",
    "app/webapp/static/style.css": ":root { --bg: #ffffff; }\n",
    f"{REF}/behind/a.css": ".v1{}\n",
    f"{REF}/crlf/a.css": ".v1{}\r\n",
    f"{REF}/edited/a.css": ".mine{}\n",
    f"{REF}/deleted/a.css": ".v2{}\n",
    f"{REF}/deleted/keep.css": ".app-only{}\n",
    f"{REF}/fork/a.css": ".mine{}\n",
    f"{REF}/never/a.css": ".v2{}\n",
    f"{REF}/icons/icons-sprite.html": _symbol("a", "M1"),
}
FORKS = f'[vendored_forks]\nfork = {{ src = "{REF}/fork", reason = "kept on purpose" }}\n'
STALE_ACCEPT = '[[design.accepted]]\ncheck = "no-such-check"\nreason = "stale"\n'
app = _repo("dlf-app-", APP)
_commit(app, {f"{REF}/deleted/a.css": None})

spec_dir = Path(throwaway_dir("dlf-spec-"))
(spec_dir / "design.md").write_text(SPEC, encoding="utf-8")


def configure(fleet_toml: str | None, claude_md: str | None = UX_APP, baseline: bool = True) -> None:
    """Put the app under one gate configuration."""
    for name, body in ((".fleet.toml", fleet_toml), ("CLAUDE.md", claude_md), (BASELINE, "{}" if baseline else None)):
        if body is not None:
            _write(app, {name: body})
        elif (app / name).exists():
            (app / name).unlink()


def lint_all(fleet_toml: str | None, claude_md: str | None = UX_APP, baseline: bool = True) -> dict:
    """The real `design_lint all` CLI on the app under one gate configuration."""
    configure(fleet_toml, claude_md, baseline)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        dl.main(["all", str(app), "--scaffold", str(scaffold), "--spec", str(spec_dir / "design.md"),
                 "--spec-dark", str(spec_dir / "design.md")])
    return json.loads(buf.getvalue())


def refiled(fleet_toml: str | None, claude_md: str | None = UX_APP, baseline: bool = True) -> dict:
    """`filing` alone under another gate configuration: the lens sections do not depend on it."""
    configure(fleet_toml, claude_md, baseline)
    return {**off, "filing": dl.filing(app, "web-app", off["contracts"], off["vendored"])}


def filed(out: dict) -> dict[str, str]:
    return {f"{r['component']}/{r['file']}": r["why"] for r in out["filing"]["vendored"]}


def rows(out: dict) -> set[str]:
    return {r["id"] for r in out["filing"]["contracts"]}


def raised(out: dict) -> set[str]:
    return {r["id"] for r in out["contracts"] if r["status"] in ("WARN", "FAIL")}


EVERY_DIFFERING = {"behind/a.css", "crlf/a.css", "edited/a.css", "deleted/a.css", "fork/a.css",
                   "never/b.css", "icons/icons-sprite.html"}

# ---- without the stage: filing is what it was ----

off = lint_all(FORKS + STALE_ACCEPT)
check(off["filing"]["gate"] == "off", "no [design_lint_ratchet] table -> gate off")
check(rows(off) == raised(off) and len(rows(off)) > 2, "gate off -> every WARN/FAIL contract row is filed")
check(set(filed(off)) == EVERY_DIFFERING, "gate off -> every FORKED or MISSING file is filed")

# ---- with the stage: what it blocks is reported and not filed ----

on = lint_all(ENABLED + FORKS + STALE_ACCEPT)
check(on["filing"]["gate"] == "blocks", "enabled, spec applies, baseline present -> gate blocks")
check(rows(on) == {"accepted-exception"},
      "gate blocks -> contract findings are not filed; the stale accepted-exception row still is")
check(filed(on) == {"behind/a.css": "behind", "crlf/a.css": "behind", "fork/a.css": "declared-fork",
                    "never/b.css": "behind", "icons/icons-sprite.html": "behind"},
      "gate blocks -> behind, never-had, trimmed-sprite and declared-fork copies are filed; "
      "edited and deleted ones are not")
check(on["contracts"] == off["contracts"] and on["vendored"] == off["vendored"] and raised(on),
      "the contracts and vendored sections report the same findings with the stage on")

# ---- the vendored lens says which each differing copy is, gate or no gate ----


def states(out: dict) -> dict[str, str]:
    return {f"{comp}/{name}": copy["state"] for comp, entry in out["vendored"]["components"].items()
            for name, copy in entry["copy_state"].items()}


check(states(on) == states(off) == {
    "behind/a.css": "behind", "crlf/a.css": "behind", "icons/icons-sprite.html": "behind", "never/b.css": "behind",
    "edited/a.css": "edited", "fork/a.css": "edited", "deleted/a.css": "deleted"},
    "every FORKED or MISSING file has a copy_state: behind, edited or deleted")
edited = on["vendored"]["components"]["edited"]
check(edited["files"]["a.css"] == "FORKED" and edited["copy_state"]["a.css"] == {
    "state": "edited", "ref": f"{REF}/edited/a.css", "path": f"{REF}/edited/a.css",
    "digest": hashlib.sha256(b".mine{}\n").hexdigest()[:16]},
    "the verdict string stays; an edited copy carries its ref, app path and content digest")

# ---- report-only rows ----

synthetic = [{"id": i, "status": "WARN", "detail": "d"} for i in ("spec-contrast", "focus-ring")]
kept = dl.filing(app, "web-app", synthetic, {"components": {}})
check([r["id"] for r in kept["contracts"]] == ["spec-contrast"], "gate blocks -> spec-contrast is still filed")

# ---- a copy whose history cannot be established is filed, and says so ----

_write(scaffold, {f"{REF}/unknown/a.css": ".v2{}\n"})
_write(app, {f"{REF}/unknown/a.css": ".mine{}\n"})
unknown = lint_all(ENABLED)
check(filed(unknown).get("unknown/a.css", "").startswith("unconfirmed: "),
      "no scaffold history for the file -> filed as unconfirmed, never dropped")
check(states(unknown)["unknown/a.css"] == "unconfirmed", "the lens reports it unconfirmed, never behind")

# ---- a gate that blocks nothing, or cannot be established ----

for label, out, gate in (
    ("enabled = false", refiled("[design_lint_ratchet]\nenabled = false\n"), "off"),
    ("no UX surface block (the stage passes unlinted)", refiled(ENABLED, claude_md=None), "off"),
    ("no baseline file", refiled(ENABLED, baseline=False), "unknown"),
    ("unreadable .fleet.toml", refiled("[design_lint_ratchet\n"), "unknown"),
    ("the stage lints another surface", refiled(ENABLED, claude_md=UX_PAGE), "unknown"),
):
    check(out["filing"]["gate"] == gate and rows(out) == raised(out),
          f"{label} -> gate {gate}, every contract finding filed")

configure(ENABLED, baseline=False)
_write(app, {".design-lint-ratchet-baseline.json": "{}"})
check(dl.gate_state(app, "web-app")[0] == "blocks", "a baseline still at the old root path counts")

_h.report_and_exit("test_filing")
