"""Stage 1 of /design-review — the capture plan.

Resolves *what* the walk visits and *where* it runs, from data no session
has to re-derive:

  * the **target**: a fleet repo named as in `hooks/projects.toml` or given
    as a path; its `webapp_port` + `browser_scheme` become the loopback base
    URL (`https://127.0.0.1:8445`), per the first-party screenshot exception
    in `docs/standards/recurring-gotchas.md` — never a third-party site;
  * the optional **`[design.review]`** block of the target's `.fleet.toml`
    (extra safe steps, no-go selectors, a theme storage key);
  * the fixed **device matrix** — the three projections the 2026-09-21 audit
    used (`iphone` WebKit / `android` Chromium / `desktop` Chromium), each
    crossed with `light` and `dark`.

Read-only by construction: the walk only clicks primary tabs and the header
Settings gear (a button that switches a view and writes nothing), sets
`details.open`, and calls `dialog.showModal()` / `close()`. Anything else
must be declared in `[design.review].extra_steps` — and even those are
limited to opening one `details` and clicking selectors; there is no `fill`,
no `submit`, and every click is refused when its element sits inside a
`no_go` selector (checked with `closest()` at click time).

`[design.review]` keys (all optional):

    theme_storage_key = "app-launcher.theme"   # localStorage key the app's theme boot reads
    tab_selector      = "[role=tab]"             # override primary-tab discovery -- resolved
                                                 # *inside* the first [role=tablist], so never
                                                 # prefix it with "[role=tablist]"
    no_go             = ["#dangerZone"]          # never clicked, nor anything inside it
    exclude_selectors = [".preview-frame"]       # embedded content (not the app's own UI): nothing
                                                 # inside it is measured or scored
    tab_ready         = {machines = ".row"}      # tab id -> selector the walk waits for (attached, up to
                                                 # 15 s) after opening that tab; never met -> the tab is
                                                 # still captured and its record says `ready.met = false`
    [[design.review.extra_steps]]
    tab      = "board"            # which tab screen the step extends
    id       = "row-kebab"        # suffix on the screen id
    click    = ".row .kebab"      # one selector to click, then measure
    wait_ms  = 12000              # optional: how long each target of this step may take to attach
                                  # (default 5000, capped at 30000; recorded on the screen). A target
                                  # still absent after it stays absent; a click is never retried
    [[design.review.extra_steps]]
    tab      = "claude"
    id       = "project-menu"
    open     = "details.projects" # optional: open this details first (not a click)
    clicks   = [".projects .row-kebab"]   # clicked in order, each vetoed by no_go
    overlay  = true               # optional: the step opens a sheet, dialog or menu. LAYOUT-11 reads
                                  # its fit on a phone; a target that never attaches is then *not
                                  # confirmed* (unmeasured), not absent
    primary  = "#sheet .done"     # optional: the action that must stay on screen in that overlay
                                  # (default: the footer's primary button, else one named Done, Save,
                                  # Add, Apply, OK or Confirm)
    synthetic = false             # true: only on the synthetic instance (below)
    [design.review.synthetic]     # optional: a throwaway instance with synthetic data
    command  = ["scripts/design_review_synthetic.py"]  # argv after the target's
                                  # venv python, run from the target root; prints
                                  # `URL=<base>` once ready, exits when stdin closes
    no_go    = [".session-open"]  # replaces the live no_go for that run only
    startup_timeout_s = 120       # the launcher may also print `STATES=<name>,<name>` before `URL=`: the surface-map
                                  # states (`walk.state`) its data holds, so the walk may open the entries that need them
    [design.review.e2e]           # optional: how `measure --e2e` runs the app's e2e suite
    command   = ["-m", "pytest", "tests/e2e", "-q"]  # argv after the target's venv python,
                                  # run from the target root (default `-m pytest tests/e2e`)
    timeout_s = 900               # the suite's process tree is killed past it (default 900)

`measure <repo> --e2e` also runs that suite with `DESIGN_SURFACE_CAPTURE` set, so
every `surface(page, name)` call in it (project-scaffolding's vendored
`tests/e2e/_surface.py`) becomes a screen of the same run (`capture.py`).

`measure <repo> --synthetic` boots the declared command instead of probing
the live app, walks the URL it prints (steps marked `synthetic = true`
included, the synthetic `no_go` in force), then closes its stdin and waits
for it to exit -- killing its process tree only if it does not. A
live walk never runs a `synthetic = true` step: those may open surfaces,
such as a session, that must not be attached to on the live app.
"""
from __future__ import annotations

import re
import socket
import ssl
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

# `fleet_repo_scan` is a sibling top-level module in skills/_lib; reached the
# same way `design_lint/files.py` reaches `git_run`.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fleet_core import (
    fleet_repo_scan,  # noqa: E402
    fleet_toml,  # noqa: E402
    wide_views,  # noqa: E402
)
from worktree_residue import WT_SEP  # noqa: E402

LOOPBACK = "127.0.0.1"

# Device profiles: name -> (engine, Playwright device descriptor name or None,
# viewport for the descriptor-less desktop). The names are part of every
# screen id (`iphone-light-board`), so they are stable API for downstream consumers of the plan.
DEVICES: Dict[str, dict] = {
    "iphone": {"engine": "webkit", "descriptor": "iPhone 13"},
    "android": {"engine": "chromium", "descriptor": "Pixel 7"},
    "desktop": {"engine": "chromium", "viewport": {"width": 1440, "height": 900}},
}
DEFAULT_DEVICES = ("iphone", "desktop", "android")
# LAYOUT-11: the two phone viewports a sheet or dialog is judged at: an iPhone with Safari's toolbars up, and without.
FIT_VIEWPORTS = ({"width": 390, "height": 664}, {"width": 390, "height": 844})
PHONE_MAX_WIDTH = 520   # a touch context at most this wide is a phone leg, the same band design.md calls the phone
THEMES = ("light", "dark")
MAP_OPENED, MAP_FAILED, MAP_BLOCKED = "opened", "failed", "blocked"   # what became of one surface-map entry's opening
MAP_BANDS = ("phone", "desktop")   # the order the map walk tries a surface-map entry in: its phone leg, then its desktop one


@dataclass
class Target:
    """Where the walk points and what the target declared about itself."""

    name: str
    root: Optional[Path]
    base_url: str
    review: Dict[str, object] = field(default_factory=dict)
    # `[design] wide_views`: tab ids exempt from the 772px measure; the error is
    # a malformed declaration, which the evaluation reports rather than guesses around.
    wide_views: List[str] = field(default_factory=list)
    wide_views_error: Optional[str] = None
    # `[design] no_chat_surface`: the app renders no chat transcript, so COMP-18 is n/a; the error is a
    # malformed declaration, which the evaluation reports rather than reads as an opt-out.
    no_chat_surface: bool = False
    no_chat_surface_error: Optional[str] = None


class PlanError(Exception):
    """A target that cannot be resolved — reported, never guessed around."""


class BadFleetToml(PlanError):
    """The target's `.fleet.toml` does not parse, so its `no_go` and other declarations are unknown."""


# The base URL a synthetic target starts with: replaced by the URL its launcher prints.
SYNTHETIC_URL = "synthetic:pending"
SYNTHETIC_STARTUP_S = 120.0


def synthetic_block(target: "Target") -> Dict[str, object]:
    """The validated `[design.review.synthetic]` block: `{command: [argv], no_go, startup_timeout_s}`.

    Raises `PlanError` naming what is wrong: no block, no root, a `command`
    that is not a non-empty list of strings, or a script (its first element)
    that is absolute, escapes the target root, or does not exist.
    """
    block = target.review.get("synthetic") if isinstance(target.review, dict) else None
    if not isinstance(block, dict):
        raise PlanError(f"{target.name} declares no [design.review.synthetic] block")
    if target.root is None:
        raise PlanError(f"{target.name} has no checkout to run its synthetic launcher from")
    command = block.get("command")
    if isinstance(command, str):
        command = [command]
    if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
        raise PlanError("[design.review.synthetic].command must be a non-empty list of strings")
    root = Path(target.root).resolve()
    script = (root / command[0]).resolve()
    if Path(command[0]).is_absolute() or root not in script.parents:
        raise PlanError(f"synthetic command {command[0]!r} must be a path inside the target checkout")
    if not script.is_file():
        raise PlanError(f"synthetic command {command[0]!r} does not exist in {root}")
    no_go = block.get("no_go")
    return {
        "command": [str(script)] + [str(c) for c in command[1:]],
        "no_go": [str(s) for s in no_go] if isinstance(no_go, list) else None,
        "startup_timeout_s": float(block.get("startup_timeout_s") or SYNTHETIC_STARTUP_S),
    }


# `measure --e2e`: the suite's argv after the target's venv python, its bound, and the vendored hook it needs.
E2E_DEFAULT_COMMAND = ("-m", "pytest", "tests/e2e")
E2E_TIMEOUT_S = 900.0
E2E_HOOK = ("tests", "e2e", "_surface.py")


def e2e_block(target: "Target") -> Dict[str, object]:
    """The `[design.review.e2e]` block with its defaults filled: `{command: [argv], timeout_s}`.

    An absent block is the default suite, never an error. Raises `PlanError`
    naming what is wrong with a declared one: not a table, a `command` that is
    not a non-empty list of strings, or a `timeout_s` that is not a positive number.
    """
    block = target.review.get("e2e", {}) if isinstance(target.review, dict) else {}
    if not isinstance(block, dict):
        raise PlanError("[design.review.e2e] must be a table")
    command = block.get("command", list(E2E_DEFAULT_COMMAND))
    if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
        raise PlanError("[design.review.e2e].command must be a non-empty list of strings")
    timeout = block.get("timeout_s", E2E_TIMEOUT_S)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise PlanError("[design.review.e2e].timeout_s must be a positive number of seconds")
    return {"command": [str(c) for c in command], "timeout_s": float(timeout)}


def exclude_selectors(review: Dict[str, object]) -> List[str]:
    """`[design.review].exclude_selectors` as a list of non-empty CSS selector strings (a bare string is one)."""
    raw = review.get("exclude_selectors") if isinstance(review, dict) else None
    if isinstance(raw, str):
        raw = [raw]
    return [s.strip() for s in raw if isinstance(s, str) and s.strip()] if isinstance(raw, list) else []


def load_review_block(root: Optional[Path]) -> Dict[str, object]:
    """The target's `[design.review]` table from its `.fleet.toml`, or `{}`.

    A missing file or block is the normal case (generic discovery covers a
    conforming fleet app with zero declarations). An unparseable file is
    reported as an error key rather than silently treated as empty: a typo in
    a `no_go` list must not turn into a click.
    """
    if root is None:
        return {}
    data, error = fleet_toml.load_checked(Path(root))
    if error:
        return {"error": f"unparseable .fleet.toml: {error}"}
    design = (data or {}).get("design")
    if not isinstance(design, dict):
        return {}
    review = design.get("review")
    return dict(review) if isinstance(review, dict) else {}


def load_no_chat_surface(root: Optional[Path]) -> tuple:
    """`(declared, error)` for `[design] no_chat_surface` in the target's `.fleet.toml`.

    Absent file, table or key is the normal case: `(False, None)`. Anything but a TOML boolean, or an unparseable
    file, is `(False, reason)` -- a typo must not turn COMP-18 into an opt-out.
    """
    if root is None:
        return False, None
    data, error = fleet_toml.load_checked(Path(root))
    if error:
        return False, f"unparseable .fleet.toml: {error}"
    design = (data or {}).get("design")
    if not isinstance(design, dict) or "no_chat_surface" not in design:
        return False, None
    raw = design["no_chat_surface"]
    if not isinstance(raw, bool):
        return False, "[design] no_chat_surface must be true or false"
    return raw, None


def declared_port(root: Optional[Path]) -> Optional[int]:
    """The loopback port a repo's own `.fleet.toml` declares (`port = ":8449"`, `8449` or `"127.0.0.1:8449"`), else None."""
    data = fleet_toml.parse(fleet_toml.read_text(root)) if root else None
    raw = (data or {}).get("port")
    m = re.search(r"(\d{1,5})\s*$", str(raw)) if isinstance(raw, (str, int)) and not isinstance(raw, bool) else None
    port = int(m.group(1)) if m else 0
    return port if 0 < port < 65536 else None


def probe_scheme(port: int, timeout: float = 3.0) -> str:
    """`https` when the loopback port completes a TLS handshake, else `http`.

    A port nothing listens on reads `http` too: the caller's listening probe then reports it as not listening,
    so no wrong scheme is ever acted on.
    """
    ctx = ssl.create_default_context()
    # security-exempt: a loopback handshake that only tells https from http; nothing is sent
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        with socket.create_connection((LOOPBACK, port), timeout=timeout) as raw, ctx.wrap_socket(raw):
            return "https"
    except (OSError, ssl.SSLError):
        return "http"


def resolve_target(
    repo: str,
    projects_toml: Optional[Path] = None,
    url_override: Optional[str] = None,
    scheme_probe: Callable[[int], str] = probe_scheme,
) -> Target:
    """Turn a repo name or path into a `Target` with a loopback base URL.

    `repo` is matched first as a `hooks/projects.toml` table name, then as a
    path whose directory name is one. `url_override` (tests, a static fixture
    page) skips the port lookup entirely but keeps the name/root resolution.
    A repo with no `webapp_port` in projects.toml falls back to the `port` its own
    `.fleet.toml` declares, the scheme probed on that loopback port, so a repo that declares
    only the latter still measures instead of stopping with BAD_TARGET). Raises `PlanError` when neither declares a port and no override was
    given — the walk must never fall back to a guessed port. Raises `BadFleetToml` when the
    target's `.fleet.toml` does not parse: its `no_go` guard would read as empty.
    """
    tables = fleet_repo_scan.fleet_repo_tables(projects_toml)
    name: Optional[str] = None
    root: Optional[Path] = None
    as_path = Path(repo)
    if repo in tables:
        name = repo
        root = Path(str(tables[repo].get("cwd_prefix", "")))
        if not root.is_dir():
            root = None
    elif as_path.is_dir():
        root = as_path.resolve()
        name = root.name
        # A `<repo>-wt-<N>` worktree measures the repo it belongs to.
        stem = name.rsplit(WT_SEP, 1)[0]
        if stem in tables:
            name = stem
    else:
        raise PlanError(f"unknown target {repo!r}: not a hooks/projects.toml repo nor a directory")

    review = load_review_block(root)
    if "error" in review:
        raise BadFleetToml(str(review["error"]))
    wide, wide_error = wide_views.load_wide_views(root)
    no_chat, no_chat_error = load_no_chat_surface(root)
    if url_override:
        return Target(name=name, root=root, base_url=url_override.rstrip("/"), review=review,
                      wide_views=wide, wide_views_error=wide_error,
                      no_chat_surface=no_chat, no_chat_surface_error=no_chat_error)

    table = tables.get(name, {})
    port = table.get("webapp_port")
    scheme = table.get("browser_scheme")
    if not port:
        port = declared_port(root)
        scheme = scheme_probe(port) if port else None
    if not port or not scheme:
        raise PlanError(
            f"{name} declares no webapp_port/browser_scheme in hooks/projects.toml and no `port` in its .fleet.toml — "
            "pass --url for a non-fleet target"
        )
    return Target(name=name, root=root, base_url=f"{scheme}://{LOOPBACK}:{int(port)}", review=review,
                  wide_views=wide, wide_views_error=wide_error,
                  no_chat_surface=no_chat, no_chat_surface_error=no_chat_error)


# The view name of the built-in Settings-gear screen: never a tab's id, so a Settings tab cannot collide with it.
SETTINGS_GEAR_VIEW = "gear-settings"


def screen_id(device: str, theme: str, view: str) -> str:
    """The stable id every consumer keys on: `iphone-light-board`,
    `desktop-dark-dialog-settings`. Lower-case, hyphen-joined, no spaces."""
    parts = [device, theme] + [p for p in view.split("-") if p]
    return "-".join(_slug(p) for p in parts)


def _slug(text: str) -> str:
    out = "".join(ch if ch.isalnum() else "-" for ch in text.lower()).strip("-")
    while "--" in out:
        out = out.replace("--", "-")
    return out or "x"


def map_legs(devices: List[str]) -> Dict[str, str]:
    """The one device of each band the map walk uses: the first phone and the first desktop this run was asked for."""
    legs: Dict[str, str] = {}
    for name in devices:
        legs.setdefault("phone" if "descriptor" in DEVICES[name] else "desktop", name)
    return legs


def device_list(names: Optional[List[str]]) -> List[str]:
    """Validate a requested device subset against `DEVICES`; default = all."""
    if not names:
        return list(DEFAULT_DEVICES)
    unknown = [n for n in names if n not in DEVICES]
    if unknown:
        raise PlanError(f"unknown device(s) {unknown}; known: {sorted(DEVICES)}")
    return list(names)
