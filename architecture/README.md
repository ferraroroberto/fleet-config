# architecture/ — fleet system map

Self-portrait of the whole `E:/automation` fleet. Built in #94; made **self-describing** in #148 (each repo declares its own card).

**Source of truth is distributed:** each repo declares its own map card in a root **`.fleet.toml`**, and **`.claude/skills/system-map/build_data.py`** aggregates those into the generated `fleet.data.js`. The layered narrative [`ARCHITECTURE.md`](ARCHITECTURE.md) (compute → connectivity → enabling tools → working apps → governance) is the human-readable companion the data must agree with. So a new repo appears on the map automatically, correct, with zero central editing — and the picture can't go stale.

## The visual: `system-map.html` → `system-map.png`

A **light-theme, horizontal, Janis-style** infographic — grouped zone panels, every project a card with a short description (at most two lines; cap below). Built as **hand-authored HTML/CSS**, chosen over Mermaid so each block carries real text and the layout is fully controlled.

**Data flow:** `fleet.data.js` (`window.FLEET = { …strict JSON… }`: governance / access / edge / compute / enabling / web / pipe / external + principles) is the file `system-map.html` renders — but it is **generated**, never hand-edited. `build_data.py` assembles it from two inputs:

- each repo's root **`.fleet.toml`** — that repo's self-declared card, authoritative when present;
- **`fleet.residual.json`** — hand-maintained: the non-repo structure (access/edge/compute/external/principles), a fallback card per repo in curated order, and an `_adopted` registry listing repos that MUST self-describe.

`tests/run_acceptance.py` asserts the fleet, the generated data, and `ARCHITECTURE.md` never drift apart, plus — hard — that fleet-config's own card matches its own `.fleet.toml`. The fleet-wide `.fleet.toml` assertions (`fleet.data.js` is exactly what `build_data.py` regenerates; no `_adopted` repo has lost its declaration; every declaration parses) still run every time and still name the drift, but report as **`SKIP` (advisory), not a failure** — their inputs are *sibling repos'* live checkouts, so a `.fleet.toml` commit in any other repo would otherwise make fleet-config's gate red and unshippable for a reason no commit here can fix (fleet-config#562). `/system-map` owns clearing them, weekly.

### Per-repo `.fleet.toml` schema

Each repo carries a `.fleet.toml` at its root declaring its one card on the map. Parsed with stdlib `tomllib` (no dependency). Required: `layer`, `icon`, `description`. Optional, used only where the card needs them:

```toml
layer       = "working-pipe"   # governance | enabling | working-web | working-pipe
icon        = "📄"             # emoji shown on the card
description  = "PDF → clean Markdown for LLMs."   # two card lines max (cap below); injected as innerHTML
# --- optional ---
display_name = "grocery"        # when the card label ≠ repo directory name
port         = ":8444"          # fixed loopback port the app serves (enabling tier)
chips        = ["whisper :8090"] # sub-services shown as chips (enabling tier)
tag          = ["→", "Notion"]  # [relation, target] edge annotation (working tiers)
shape        = "webapp-tray"    # which canonical layout the repo is held to; not shown on the card
extra_roots  = ["custom_components"]  # top-level dirs the shape does not list but the repo deliberately has
```

| Field | Required | Maps to | Notes |
|---|---|---|---|
| `layer` | ✓ | section (`governance`/`enabling`/`web`/`pipe`) | enum above; `working-web`→`web`, `working-pipe`→`pipe` |
| `icon` | ✓ | `ic` | one emoji |
| `description` | ✓ | `ds` | injected as innerHTML — write `&amp;`/`<b>` exactly as it should render; capped per layer (below) |
| `display_name` | | `nm` (+ `repo`) | only when the label differs from the repo dir name |
| `port` | | `port` | enabling cards render it; `:NNNN` form |
| `chips` | | `chips` | enabling cards |
| `tag` | | `tag` | working cards; `[relation, target]` |
| `shape` | | — | one of `webapp-tray`, `streamlit`, `pipeline-cli`, `skills-governance`, `node`, `static-site`, `agent-workspace`, `service` (the ids of project-scaffolding's repo-layout doc); the one enum is SHAPES in skills/_lib/fleet_core/fleet_toml.py; read by the scaffold's layout check, not rendered |
| `extra_roots` | | — | list of top-level directory names the shape does not list but the repo deliberately has (for example `custom_components`); a justified exception declared once, in data |

`build_data.py` validates both: an unknown `shape` or an `extra_roots` that is not a list of directory names is an error naming the repo and the value. Dormancy is not a `.fleet.toml` field; the per-repo active/dormant status lives in `hooks/projects.toml`.

### Optional contract keys: `interfaces`, `owns`, `not_owns`, `depends_on`

A card says what a repo is. These four keys say what it exposes, what it is and is not responsible for, and which fleet repos it relies on, so the coupling between repos is data instead of something found by reading code:

```toml
interfaces = [
  { name = "messages", kind = "http", doc = "docs/api.md" },
  { name = "hub-cli",  kind = "cli",  doc = "README.md" },
]
owns       = ["LLM routing", "model ports"]
not_owns   = ["model weights", "job scheduling"]
depends_on = ["voice-transcriber", { repo = "app-launcher", interface = "jobs" }]
```

| Key | Maps to | Rule |
|---|---|---|
| `interfaces` | `ifs` | list of `{name, kind, doc}`; `kind` is `http`, `cli`, `file` or `lib`; `doc` is a path in this repo that must exist on its committed default branch; names unique |
| `owns` / `not_owns` | `owns` / `not_owns` | short lists of non-empty strings |
| `depends_on` | `deps` | each entry is a fleet repo name or `{repo, interface}`; the repo must be in the fleet (`hooks/projects.toml` minus `architecture_ignore`) and not the repo itself |

`skills/_lib/fleet_core/fleet_contracts.py` is the one validator. A malformed key is an error naming the repo. A `depends_on` outside the fleet or an interface `doc` missing from the repo is refused by repo name the same way an over-cap description is: the repo keeps its residual fallback card and `build_data.py` exits 1. The keys render in two places: `system-map.mmd` draws each `depends_on` as a dotted edge (labelled with the interface when one is named), and the generated [`CONTRACTS.md`](CONTRACTS.md) lists every declared interface with a link to its doc, plus each repo's ownership and dependencies. `render_mermaid.py` writes both, and through `render_guide.py` also the per-repo list in [`docs/fleet-guide.md`](../docs/fleet-guide.md), the human-readable guide to the fleet.

**Undeclared coupling.** `build_data.py --coupling` reads each non-governance repo's committed tree and reports every reference to another fleet repo that its `depends_on` does not cover: a sibling path (`automation/<repo>`, `../<repo>`) or a loopback URL on a port another card declares (`port`, or a `:NNNN` in `chips`; a port two repos share counts as declared when either is). Markdown, `.fleet.toml` and test files are not scanned, because a repo named in prose or used as fixture data is not a runtime dependency. Governance repos are skipped because configuring every repo is their role. A reviewed false positive (sample job data, a path in a docstring, an input placeholder) is exempted in the repo's own card, never in a central list:

```toml
[contracts]
ignore_refs = [
  { path = "config/jobs.sample.json", repo = "app-launcher", why = "sample job data naming a sibling script" },
]
```

`path` is a repo-relative file or directory, matched literally (no globs, no leading `/`, `..` or `:`); it is excluded from the `git grep` itself, so an ignored file never uses up the one hit the report keeps per target. The whole path is skipped, not only its references to `repo`, so name the single file. `repo` is the fleet repo the reference points at (it must be in the fleet and not the repo itself) and `why` is required and non-empty: the entry is a reviewed claim, and a build-time read of a sibling or a `.env.example` URL is a real dependency to declare, not to ignore. `[contracts]` holds only `ignore_refs`; the key steers the scan and is not shown on the map card. A card without it behaves as before. The check exits 1 on an undeclared reference, on a repo reported as `NOT SCANNED` (never treated as clean), and on a card `build_data` refused (over the description cap, so its `depends_on` is never read; reported as `COUPLING CARD REFUSED`). `/system-map` runs it as a failure of that run; it stays out of fleet-config's acceptance gate because its inputs are sibling checkouts that no commit here controls.

**Description cap (fleet-config#1250).** A description must fit two lines of its card, so the cap depends on the card's width and font, i.e. on the layer:

| `layer` | Cap (characters, as written) | Measured two-line fit |
|---|---|---|
| `governance` | 130 | 137 (513 px card, page font) |
| `enabling` | 80 | 84 (232 px card, 12 px) |
| `working-web` | 95 | 98 (234 px card, 10.5 px) |
| `working-pipe` | 70 | 72 (181 px card, 10.5 px) |

Measured by rendering `system-map.html` in headless Chrome and growing a plain-prose sentence inside each card's `.ds` box until it wrapped to a third line; each cap rounds down to keep a margin. Markup counts as written (`&amp;` is five), which only errs short. One clause is the target: detail goes in `chips` or `tag`, or stays in the repo's README. `DESCRIPTION_CAP` in `build_data.py` is the authoritative copy of the numbers; project-scaffolding's `.fleet.toml` header comment restates them so every new repo inherits the rule (project-scaffolding#322). Over the cap, `build_data.py` refuses the declaration by repo name and keeps that repo's residual fallback card (a repo with no fallback card fails the build outright), exiting 1 so `/system-map` reports it. `tests/run_acceptance.py`'s `description_cap` checks fail hard if any card in the committed `fleet.data.js` or any residual fallback card is over the cap; a sibling's over-cap `.fleet.toml` shows up in the advisory `every present .fleet.toml is valid` line. If the map's CSS changes card widths or fonts, re-measure and update this table, `DESCRIPTION_CAP` and the scaffold comment together.

**Keep it current:** update `.fleet.toml` in the same PR as any material change (layer, port, role, description, exposed services). A repo listed in the residual's `_adopted` registry whose `.fleet.toml` goes missing is reported by the drift test (advisory here, gating in `/system-map`). After editing any `.fleet.toml`, run `E:/automation/fleet-config/.venv/Scripts/python.exe .claude/skills/system-map/build_data.py` to regenerate `fleet.data.js`.

### Optional per-repo `[vendored]` table (fleet-config#338)

An adopter of a `project-scaffolding`-sourced component — the `_vendored/` UI
library (`app/webapp/static/_vendored/<component>/`) or a machine-local
primitive like the tray lifecycle (`app/tray/tray_lifecycle.ps1` and kin) —
records that fact in its own `.fleet.toml`, one entry per component:

```toml
[vendored]
nav = { src = "app/webapp/static/_vendored/nav", sha = "<scaffold commit>", dest = "app/webapp/static/_vendored/nav" }
```

| Field | Meaning |
|---|---|
| `src`  | path inside `project-scaffolding` the component lives at (a directory for a UI component, a single file for a tray primitive) |
| `sha`  | the scaffold commit this adopter's copy was last vendored from |
| `dest` | path inside the adopter repo the component was copied to — usually identical to `src` |

**Written by the skill, not by hand.** `/propagate-vendored` (`skills/propagate-vendored/`)
writes the entry on first adoption and bumps `sha` on every successful
re-vendor; a human never hand-edits it. This is the same anti-staleness
contract as the rest of `.fleet.toml` ("keep it current in the same PR as the
change") — here "the change" *is* the propagation PR, so the invariant holds
by construction rather than by discipline. `skills/_lib/vendored_drift.py`
reads every adopter's `[vendored]` table across the fleet to answer "who's
behind" as a query instead of a periodic manual audit.

**Why `.fleet.toml`, not a separate `VENDORED.lock`:** the map-build machinery
(`.claude/skills/system-map/build_data.py`'s `card_from_toml`) already parses
`.fleet.toml` with `tomllib.loads` and only ever reads its own named keys via
`dict.get(...)` — confirmed empirically (`card_from_toml` on a `.fleet.toml`
carrying an extra `[vendored]` table returns the same card as one without it,
no `KeyError`, no drift-test failure). An unrecognized top-level table is
silently ignored, so adding `[vendored]` costs nothing on the map-build path.
One file per repo to read instead of two, and it's already the place every
repo declares its map card — a second propagation-status file would just be
one more thing to keep in sync with reality. Full decision writeup, including
what would have flipped the answer to `VENDORED.lock`, is in
`skills/propagate-vendored/README.md`.

**Its mirror image lives in the scaffold: the `[components]` catalog
(project-scaffolding#230).** `[vendored]` says what an adopter *copied*;
`project-scaffolding`'s own `.fleet.toml` carries a `[components]` table saying
what the scaffold *publishes* — `<manifest key> = { src = "<path in the scaffold>" }`,
one entry per vendor-verbatim component, and **only** that repo carries it.

```toml
[components]
nav       = { src = "app/webapp/static/_vendored/nav" }
no_window = { src = "src/no_window.py" }
conventions_ratchet = { src = "scripts/conventions_ratchet.py", requires = ["conventions_readers"] }
conventions_readers = { src = "scripts/conventions_readers.py" }
```

An optional `requires = ["<manifest key>", …]` names the siblings a component loads at
runtime. `/propagate-vendored` expands every named component with its requirements,
transitively, and adds a required component a repo does not hold yet (an `add` entry in
that repo's single PR); a requirement the catalog does not list, or whose files are
missing at the scaffold tip, blocks the components that need it and exits 3 rather than
planning a partial wave (fleet-config#1928).

Without it, `/propagate-vendored`'s adopter list — built from `[vendored]`
entries — cannot see a repo that carries a component and declared nothing, so a
wave re-vendors the declarers, reports success, and leaves the rest stale with
nobody told (`#228` reached one repo out of seven that way). With it,
`skills/_lib/vendored_drift.py` hashes every fleet repo's copy of a *known*
component path and reports `undeclared_carriers` by name, plus a `coverage`
block the skill must state out loud. A scaffold checkout with no `[components]`
table makes carrier detection report `catalog_known: false` — *could not look*,
never *nothing to find*.

Both sides of every hash comparison read **committed blobs**, not the working
tree: these checkouts store LF and check out CRLF, so a filesystem-side read
would differ from its own blob in every line of every text file and report
universal false drift.

### Optional per-repo `[cert]` table (fleet-config#418)

A repo that has triaged and disproved a `cert-drift` finding — `skills/_lib/cert_drift.py`
flagging it as tailnet-reachable and still self-signed-only, when it structurally
isn't (e.g. `tailscale cert` can't serve its loopback SANs) — declares that verdict
once, durably, instead of relying on prose the detector re-parses every sweep:

```toml
[cert]
not_applicable = true
reason         = "tailscale cert cannot serve this app's loopback SANs"
disproof       = "https://github.com/<owner>/<repo>/issues/151"
```

| Field | Meaning |
|---|---|
| `not_applicable` | must be `true` to opt out; any other value is ignored |
| `reason` | one line, folded into the `REASON=` output of `cert_drift.py detect` |
| `disproof` | link to the issue/comment where the finding was triaged |

`classify()` treats this as the highest-precedence signal — always `clean`,
before the three tailnet/self-signed/ts-cert signals are even consulted. This
is the only guard against `audit_issue.py` refiling a closed-as-not-planned
`cert-drift` issue: its dedup only queries *open* issues, so a closed verdict
is otherwise invisible to the next sweep. Same silent-if-unrecognized parsing
as `[vendored]` above — adding `[cert]` costs nothing on the map-build path.

### Optional per-repo `[[design.accepted]]` table (fleet-config#836)

A repo that examined a `design_lint` contract finding and accepted it records
that verdict here. This table in the repo's own `.fleet.toml` is the **only**
place a design exception lives: not `CLAUDE.md` prose, not TOML comments, which
the lint never reads. Without an entry, `/design-sync` files the same finding
again on every sweep: local-llm-hub-lite's `app-icon-family` FAIL was filed
four times.

The minimal entry is two lines. It accepts a repo-level finding, one with no
evidence file (for example `rendered-leg`) (fleet-config#1322):

```toml
[[design.accepted]]
check  = "rendered-leg"
reason = "no live instance on this host; the rendered leg runs in CI"
```

A finding that names an evidence file also needs `target` and its exact
`detail`. The typical case is a fork whose divergence from upstream is
deliberate:

```toml
[[design.accepted]]
check        = "app-icon-family"
target       = "app_web/static/index.html"
detail       = "shared brand_gen.render_set generator not adopted"
reason       = "icons are byte-identical copies of upstream's generated set; lite refuses the generator dependency"
record       = "https://github.com/<owner>/<repo>/issues/23"
identical_to = "../local-llm-hub"
paths        = ["app_web/static/icon-180.png", "app_web/static/manifest.webmanifest"]
```

| Field | Meaning |
|---|---|
| `check` | required; a `contracts` result id (the finding's `id`) |
| `reason` | required; one line saying why the finding is accepted |
| `target` | optional; the finding's evidence file, repo-relative, line number dropped. Without it, the entry matches only a finding with no evidence file |
| `detail` | required with `target`, optional without; the finding's detail string. Every `path:line` location inside it is compared with the line number dropped, so an edit above a flagged element in any named file doesn't strand the entry; the rest is an exact match. When a new problem appears in the same check, the message changes and the finding is raised again. Without `detail`, a repo-level entry accepts that check whatever its detail says |
| `record` | optional; link to where it was triaged |
| `identical_to` + `paths` | optional, and only as a pair: a repo path, relative to this repo's root in its primary checkout (a linked git worktree resolves it from there, so a temporary one still finds the sibling), plus the files whose **committed** blobs must hash identical in both repos |

`skills/_lib/design_lint/accepted.py` applies it to the `contracts` output
every run. A match becomes `status: "ACCEPTED"` and stays in the output, never
dropped. The declared assertion is re-verified every run. If it fails, or can't
be established (for example the sibling repo is missing or a blob can't be
read), the finding keeps its WARN/FAIL status with the reason appended, because
unknown is never accepted. A malformed entry, or one that matched no WARN/FAIL
finding, becomes an `accepted-exception` WARN row, so a stale declaration shows
up instead of lingering. This table lives beside the reasoning it records.
Prose in `CLAUDE.md` can't be parsed reliably, and a separate sidecar file would
be one more thing to keep in sync. Same silent-if-unrecognized parsing as
`[vendored]`/`[cert]`, so adding it costs nothing on the map-build path.

The same table also carries a `/design-review` **rubric-rule exception**
(fleet-config#974) — an entry keyed by `rule` instead of `check`:

```toml
[[design.accepted]]
rule   = "COMP-02"
reason = "icon boxes follow the upstream set; the 16/20/24 steps are not adopted here"
record = "https://github.com/<owner>/<repo>/issues/31"
```

| Field | Meaning |
|---|---|
| `rule` | required; a `design.rubric.toml` rule id (`TOUCH-01`, `COMP-02`, …) |
| `reason` | required; one line saying why the rendered finding is accepted for this repo |
| `record` | optional; link to where it was triaged |

`skills/_lib/design_review/filing.py` reads it when the review files: a
failing rule with an entry is listed under `## Accepted` in the repo's managed
`design-review` issue, never under `## Findings`, and in fleet mode the repo is
not counted toward promoting that rule to the scaffold list. An entry whose
rule fails nowhere this run is reported as a `PROBLEM=` line, so a stale
declaration is visible. The two loaders ignore each other's entries — a
`rule`-keyed entry raises no `accepted-exception` row in `design_lint`, and a
`check`-keyed one is not a rubric exception — so one table serves both skills.

### Optional per-repo `[design] wide_views` key (fleet-config#1113)

design.md's Layout rule is that width follows the shape of a view's content: a one-dimensional view (settings, a form, one list, a detail) keeps the 772px measure, and a two-dimensional one (board lanes, a many-field table, a tree with attribute columns, calendar days) may span the window. An app names its two-dimensional views once:

```toml
[design]
wide_views = ["board", "table", "today"]
```

| Field | Meaning |
|---|---|
| `wide_views` | optional; a list of non-empty view ids, the same tab ids the `/design-review` walk derives (`desktop-light-<id>`). An undeclared view keeps the measure |

`skills/_lib/fleet_core/wide_views.py` is the one reader. `/design-review` records the list in `metrics.json`, and LAYOUT-06 fails a declared view that does not fill the window and an undeclared one-dimensional column wider than the measure. An undeclared master-detail does not fail as a stretched column, whether its detail pane is docked outside the tab's pane or sits beside the list inside it (`layout.pane_split`, fleet-config#1361); a declared entry stays authoritative and still has to fill the window. `design_lint`'s `desktop-measure` cannot see views, so with wide views declared and no 772px cap in the CSS it returns WARN, not FAIL, and leaves the other views to LAYOUT-06. A malformed key is never read as empty or as an exemption: LAYOUT-06 reports it as unmeasured, and `desktop-measure` keeps its FAIL with the reason. Same silent-if-unrecognized parsing as the other `[design]` keys.

### Optional per-repo `[design] no_chat_surface` key (fleet-config#1443)

COMP-18 (a who-when header repeated inside one chat turn) can only be measured where the walk reaches a rendered chat transcript. An app with no chat surface at all never will, so the rule would stay `unmeasured` for it forever. Such an app declares that once:

```toml
[design]
no_chat_surface = true
```

| Field | Meaning |
|---|---|
| `no_chat_surface` | optional; `true` or `false`. `true` means the app renders no chat transcript, so COMP-18 reads `n/a` on every screen without a turn, with the reason "app declares no chat surface" stated in the report. Undeclared keeps today's behaviour: `unmeasured` when no transcript is reached, measured when one is |

`skills/_lib/design_review/plan.py` (`load_no_chat_surface`) is the one reader. `/design-review` records the value in `metrics.json` and COMP-18 alone consumes it. A declared app whose walk does reach a turn header is still measured, never silenced: the screens without a turn say the declaration conflicts, and a failing run carries it in the evidence. A non-boolean value or an unparseable file is reported as `unmeasured` with the reason, never read as an opt-out. This is not a general per-rule n/a switch: COMP-18 is the one rule whose subject is structurally absent from some apps. An app opts in from its own repo; none is declared centrally.

### Optional per-repo `[design] slide_styles` key

Projected slides use their own sizes. An app names those files so `design_lint`'s `type-style` leaves them out; it never guesses from a file name.

```toml
[design]
slide_styles = ["app/static/slides.css", "app/static/deck/*.css"]
```

| key | meaning |
|---|---|
| `slide_styles` | optional; a list of repo-relative paths or `fnmatch` patterns of stylesheets, pages or scripts that only draw projected slides. A value that is not a list of paths, or an unparseable file, is a `type-style` finding and leaves nothing out |

### Optional per-repo `[worktree]` table (fleet-config#620)

`skills/_lib/worktree_claim.py` junctions a repo's `.venv` into every fresh
`/issue-start` worktree so a 24-repo fleet never recreates heavy venvs per
worktree. A repo whose own gate also needs a *different* gitignored,
untracked path — a vendored install, a model cache — declares it here so
that path gets junctioned too, instead of the worktree silently lacking it
and failing its own gate for a reason that looks like the issue being built,
not the isolation primitive:

```toml
[worktree]
extra_junctions       = ["vendor/comfyui"]
blank_config_keys     = ["mirror.dir", "mirror.backup_dir"]
secret_config_keys    = ["auth.token"]
read_safe_config_keys = ["projects_dir", "apps_scan_root"]
primary_instance_ok   = false
disposable            = ["webapp/e2e-autoboot-*"]
```

| Field | Meaning |
|---|---|
| `extra_junctions` | list of paths, relative to the repo root, to junction into a worktree alongside `.venv` |
| `blank_config_keys` | dotted keys in a copied `config/*.json` that point at real, machine-bound state (a synced mirror/backup folder, another repo's database) — blanked to `""`/`[]` in the worktree's copy instead of carrying the primary's real path across (fleet-config#713) |
| `secret_config_keys` | dotted keys in a copied config whose values must never be reproduced in a worktree (a live credential, a secrets sub-table) — removed outright from the worktree's copy, whatever the value's type. Additive: applied on top of whichever blanking mode is in force, never disabling the default heuristic (fleet-config#839) |
| `read_safe_config_keys` | dotted keys the app only ever **reads**, exempted from the default blanking heuristic so a side instance booted out of the worktree can actually reach them. Additive and fail-closed: an undeclared key is still blanked, and an explicit `blank_config_keys` entry wins over a read-safe one (fleet-config#937) |
| `primary_instance_ok` | literal `true` if this repo's lanes genuinely run out of the primary checkout (`life-os`, whose gitignored identity/context/state exist only there). Read by `side-instance-preflight`; anything but a literal `true` — absent, a string, malformed — refuses, because the refusal is the default (fleet-config#937) |
| `disposable` | globs of gitignored throwaway run output, relative to the repo root. The worktree sweep and `remove-worktree` do not keep a tree for a match; every other ignored file still does. Read from the primary checkout; `*` stays inside one path segment, so name the files, never a blanket `*.log` |

`.venv` is always junctioned first and remains the *only* target when this
table (or `.fleet.toml` itself) is absent — an undeclared repo behaves
exactly as before. A declared path that doesn't exist in the primary is
skipped, never a setup failure. Same silent-if-unrecognized parsing as
`[vendored]`/`[cert]` above — adding `[worktree]` costs nothing on the
map-build path.

A repo that declares no `blank_config_keys` (no `[worktree]` table, or the
table without that key) gets a conservative built-in default instead of no
protection at all: any string value in the copied config that looks
machine-bound — an `{onedrive}`-style template placeholder, or an absolute
Windows path — is blanked, list entries filtered the same way. An explicit
empty list (`blank_config_keys = []`) opts a repo out of that default
heuristic entirely.

`read_safe_config_keys` only ever modulates that default heuristic, and only
in the safe direction. A repo that declares `blank_config_keys` has already
named its blanking set exactly, so an entry there wins over a read-safe one:
the dangerous mistake is failing to blank a path the running app **writes**,
which points a worktree instance at the owner's live state. Exemption is by
exact dotted key or declared sub-table; anything undeclared — including a key
added to the config after the list was written — keeps being blanked.

`secret_config_keys` is independent of that choice: declaring it switches
nothing off, and a repo that declares it alongside `blank_config_keys` gets
both. A repo that declares neither copies exactly as before. It applies to the
copied `config/*.json` and gitignored root `*.json` files, not to `.env`.

### Optional per-repo `[verify]` table (fleet-config#1522)

A web app declares its machine-readable launch recipe here. `project-scaffolding`'s
`scripts/gen_verify_skill.py` reads it to write the app's own `verify-<app>` skill
(its Launch section) and to decide whether that skill's maintain mode
(`--check`) can run. Procedure and limits live in the scaffold's
`docs/testing/verify-skill.md`; this section owns the schema.

```toml
[verify]
boot           = "tests/e2e/conftest.py::boot_instance"   # a callable the e2e suite boots, or an argv list
live_optin_env = "FS_E2E_LIVE"                            # the opt-in Launch must never set
ready_path     = "/healthz"                               # optional, default /healthz
data_dir_env   = "FS_DATA_DIR"                            # optional, default <APP>_DATA_DIR
```

| Field | Required | Default | Meaning |
|---|---|---|---|
| `boot` | ✓ | none | how a disposable instance is started: a string `path::callable` the e2e suite already boots (the generated Drive nodes use it), or an argv list run from the repo root |
| `live_optin_env` | ✓ | none | the environment variable that points the e2e suite at the live app; the generated Launch states it is never set |
| `ready_path` | | `/healthz` | the path whose `GET` returning 200 means the instance is ready; `--check --live-url` probes it |
| `data_dir_env` | | `<APP>_DATA_DIR` | the variable that points the app at an empty scratch data dir (`<APP>` is the upper-cased repo slug) |

**A missing key is never guessed.** The table itself is optional: a repo with
no `[verify]`, or one missing `boot` or `live_optin_env`, gets a visible
`FILL:` line in the generated `SKILL.md` and `--check` reports `blocked` until
it is filled. That is the generator's state, not a map-build error, and the
two optional keys fall back to their defaults silently.

**Costs nothing on the map-build path.** Same silent-if-unrecognized parsing as
`[vendored]`/`[cert]`/`[worktree]` above: `card_from_toml` reads only its own
named keys. Checked with a string `boot`, an argv-list `boot` and an empty
`[verify]` table: each returns the card of the same file without the table, and
`build_data.py` against the live fleet (app-launcher carries a `[verify]`
table) leaves its card unchanged. No schema check rejects an unknown table, so
adopting `[verify]` adds no required key to any existing repo.

### Optional per-repo `[upstream]` table

A repo built from an outside source repo records how far it has brought that
source's merged work in. `/upstream-sync` and `/downstream-sync` write it
through `skills/_lib/upstream_sync/` (procedure: `docs/skills/upstream-sync.md`);
nobody edits it by hand.

```toml
[upstream]
url = "https://github.com/<owner>/<repo>"
branch = "main"
synced_sha = "<last source commit accounted for>"

[[upstream.skipped]]
sha = "<source commit>"
reason = "<why it does not belong here>"

[[upstream.offered]]
local_sha = "<local commit that built the feature>"
feature = "<the feature, in public-safe words>"
source_issue = 7  # optional: the issue it was filed as on the source
```

| Field | Meaning |
|---|---|
| `url` | the source repo, fetched as the fetch-only remote `upstream-sync` |
| `branch` | the source branch whose first-parent history is tracked (default `main`) |
| `synced_sha` | the watermark: every source item up to here is merged locally or skipped |
| `skipped` | source items deliberately left out, each with its reason; kept after the watermark passes them |
| `offered` | local features `/downstream-sync` handed back as specs; optional, a table without it reads as none offered; an entry is retired when `/upstream-sync` ports the source's version over it |

**Forward only, never over a gap.** The watermark moves only over a contiguous
run of merged or skipped items, so an item that failed or was never worked
holds it. The table is the only provenance record: no commit, issue or PR text
names the source.

**Costs nothing on the map-build path.** `card_from_toml` reads only its own
named keys, so a repo carrying `[upstream]` gets the same card as without it.

### Local specs — kept out of git 🔒

The committed `DATA.compute` (and the committed `system-map.png`) show **placeholder** hardware specs. Real GPU/CPU/RAM are personal detail, so they live in **`system-map.local.js`** (gitignored via `*.local.*`). `system-map.html` loads it with a plain `<script>` tag — works under `file://`, no CORS — and merges `window.LOCAL` over the placeholders. Missing on a fresh checkout → harmless 404, placeholders stay.

```powershell
cp system-map.local.example.js system-map.local.js   # then edit in your specs
```

So a local render shows your real specs; anything pushed (PNG, HTML, the issue, Telegram) shows placeholders.

### Render

Regenerate the data first if any `.fleet.toml` or the residual changed: `E:/automation/fleet-config/.venv/Scripts/python.exe .claude/skills/system-map/build_data.py`. Data is then inline, so **no web server is needed** (unlike a `fetch()`-based page) — render straight from `file://`:

```powershell
cd architecture
# measure first (DIMS logged to stderr), then screenshot at that size:
& "C:/Program Files/Google/Chrome/Application/chrome.exe" --headless=new --disable-gpu `
  --enable-logging=stderr --v=0 --virtual-time-budget=8000 --window-size=400,300 `
  --screenshot=_m.png "file:///$($PWD.Path -replace '\\','/')/system-map.html"   # read "DIMS w h"
& "C:/Program Files/Google/Chrome/Application/chrome.exe" --headless=new --disable-gpu `
  --hide-scrollbars --force-device-scale-factor=2 --window-size=<w>,<h> `
  --virtual-time-budget=8000 --screenshot=system-map.png "file:///$($PWD.Path -replace '\\','/')/system-map.html"
```

### Render gotchas (kept from the Mermaid exploration)

1. Measure the page's `scrollWidth/scrollHeight` (logged to console as `DIMS w h`), then size the screenshot window to it — no empty canvas, nothing clipped.
2. If a future variant `fetch()`es a sibling file, `file://` blocks it via CORS — serve over `http://` then. Inline data (as here) avoids it.
3. Verify legibility by cropping the rendered PNG to full-res regions (e.g. with PIL) and inspecting — the on-screen thumbnail downscales too far to trust.

> History: an earlier dark, vertical **Mermaid** auto-layout lost too much information and was retired in favour of this doc-first HTML/CSS approach.

## The config & convention map: `config-map.html` → `config-map.png`

A second weekly map, the **descriptive** companion to `/context-audit` (which is prescriptive — it flags drift). Where the system map answers *"what runs in the fleet?"*, the config map answers *"what configuration does each coding agent get, and what's universal vs repo-specific?"* — the per-agent capability matrix (Claude Code · Codex · Pi · Copilot · Antigravity), the skill inventory (universal / fleet-orchestration / repo-specific), the hook inventory (blocking vs nudge, the Claude-full vs Codex-subset split), and the convention surface (`global-CLAUDE.md`, the design system, the single-home-by-altitude rule). Built in #207.

**Derived, not declared.** Unlike the system map (per-repo `.fleet.toml` cards aggregated), config is centralized in `fleet-config`, so [`.claude/skills/config-map/build_data.py`](../.claude/skills/config-map/build_data.py) *introspects* it into the generated `config.data.js` (`window.CONFIG = { …strict JSON… }`):

- the per-agent matrix wiring → parsed from `install.ps1`'s `$Items` link table + which 5 hooks Codex wires in `codex-hooks.json`;
- universal skills → `skills/*/SKILL.md`; fleet-orchestration skills → `.claude/skills/*/SKILL.md` (+ `run-weekly.bat` = the scheduled flag);
- hooks → `hooks/*.py` (purpose from the module docstring, blocking from a `block(`/`exit(2)` call) + wiring from `settings.template.json`;
- repo-specific skills → a git sweep of each fleet repo's committed `.claude/skills` (same committed-state read the system map uses for `.fleet.toml`);
- convention coverage → committed `CLAUDE.md` / `.fleet.toml` per repo.

The thin hand-maintained input is [`config.residual.json`](config.residual.json) — only what can't be derived: the agent columns, the matrix row structure (non-derivable cells carry an `annot`), the universal-skill scope set, the project-wired hooks, and the conventions prose. `tests/run_acceptance.py` checks `config.data.js` is exactly what `build_data.py` regenerates — advisory (a `SKIP` line, not a failure), because the sweep reads sibling repos; `/config-map` owns clearing it, weekly. **By construction the dataset holds only wiring/structure — never a secret** (`build_data.py` reads the committed `settings.template.json`, never the live `~/.claude/settings.json`).

Regenerate + render the same way as the system map:

```powershell
E:/automation/fleet-config/.venv/Scripts/python.exe .claude/skills/config-map/build_data.py     # introspect → config.data.js
E:/automation/fleet-config/.venv/Scripts/python.exe .claude/skills/config-map/render.py          # config-map.html → config-map.png (2×)
```
