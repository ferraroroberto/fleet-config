# design-sync lint output: what each section means (step 3)

Loaded on demand from the `/design-sync` skill (`SKILL.md`, step 3), which keeps the `design_lint all` command and the actions that follow from each section. Step numbers refer to that file.

The five lens sections it returns, plus `filing`, and what each means:

- **`tokens`** — spec-role → app-var mapping via the built-in alias table
  (`--bg`→`colors.canvas`, `--ink`→`colors.fg`, `--on`→`colors.success`, …),
  compared per theme. `matched` needs no action; every `drift` entry
  (`value-drift` or `missing-theme-value`) and `missing` role is a candidate
  finding; `unmapped` is the list the LLM resolves (step 4a).
- **`adoption`** — per family (color, font-size, radius, spacing):
  `tokenized / total` declaration ratio + up to 40 escapee `file:line`s + the
  literal-value histogram. This is the "how much, where" lens (#234): a
  correct-*valued* token used nowhere still scores low here. Ratios trend
  across weekly sweeps (#180). Counts app-authored CSS only, the same
  exclusion the contracts apply (#940) — a vendored library will never use
  our tokens and we will never repaint it, and because the escapee list is
  capped one bundled library otherwise crowds the real findings out of it.

**Third-party vs `_vendored/` (#940).** A `vendor/` path segment marks a
genuinely third-party library bundled for offline use (Leaflet, xterm.js):
out of scope for every check that judges what the *app authored* — button
tiers, hit targets, icon sets, native checkboxes, token adoption — because
there is no fix available in the repo that vendored it. `_vendored/` is the
opposite: those are `project-scaffolding`'s own components, and they stay
fully in scope (the nav contract keys on them). The match is an exact path
segment, never a substring, so `vendor` cannot read as a prefix of
`_vendored`. The rule lives in one place, `design_lint/files.py`'s
`is_third_party`, which also states which blob a newly added contract should
read.

**The repo that publishes the components.** An app's copy in `_vendored/` is
the `vendored` lens's to judge, so the value contracts (colours, sizes,
shadows, tints, corners) skip it. `design_lint contracts --publisher DIR` is
the other side, for `project-scaffolding`'s own gate: it judges the component
files under DIR as the repo's own source, leaves out the `demo/` gallery, and
answers `NA` to a check that needs an app around the components. Its first row,
`published-components`, says how many files were judged; none is exit 3.
`/design-sync` never passes the flag.

**Only what the app renders (#2537).** No lens reads the top-level `docs/`
tree (design studies, dated reports) or a `test/` / `tests/` folder: a finding
there has no fix in the app. A nested `static/docs/` is a served view and
stays in scope, and a `web-page` repo whose `docs/index.html` exists publishes
from `docs/`, so it is read. The rule is `design_lint/files.py`'s `app_files`.
- **`contracts`** — PASS/WARN/FAIL/NA (or ACCEPTED, below) per design.md-v2 component contract,
  one per line below:
  - **focus ring** — tokenized `:focus-visible` ring.
  - **reduced motion** — `prefers-reduced-motion` respected.
  - **desktop measure** — the centered 772px desktop measure; an app that declares `[design] wide_views` in its `.fleet.toml` (#1113) gets a WARN, not a FAIL, when no cap exists — the other views are `/design-review`'s LAYOUT-06.
  - **switch on-track** — on-track color = the accent (`accent-fill`, #1200);
    FAIL if it is green (`success`), WARN if it cannot be resolved to either.
  - **toast neutral** — no rule on a `toast`/`snackbar` selector draws a green
    (success token, `--on`, or a green literal) background or border (#1200);
    NA when the app has no toast CSS. Only a real error tints.
  - **icon button unpainted** — the app's `--close-bg` (the vendored header
    toggles' and modal close's fill) is `transparent` (or zero-alpha) in every
    theme that sets it, or is unset, which takes the scaffold's transparent
    default: PASS. Any fill FAILs, because an icon button is a glyph on nothing
    (#1259). NA when the app neither sets nor reads `--close-bg`. This contract
    owns `--close-bg`, so it is never an `unmapped` leftover for step 4a.
  - **token values** — every custom property that maps to a spec role carries
    the spec's value in both themes (a `var()` alias is followed), and every
    non-optional role has one. Same data as the `tokens` lens, as one gate row.
  - **hardcoded colour** — no colour literal outside a custom property. A value
    derived from a token (`rgb(from var(--x) …)`) passes; shadows, filters and
    masks are not judged.
  - **font scale / font stack** — a px or rem `font-size` is on the type scale
    (13px only for mono text), and no web font or non-system family is used.
  - **tile fill scope** — the five `tile-*` fills appear only on tile selectors.
  - **touch action** — `touch-action: manipulation` is declared.
  - **browser dialog** — no `confirm()`, `alert()` or `prompt()` call.
  - **nav tabs / nav fades** — at most `maxTabs` labelled tabs, Settings never
    one; no app rule draws on `body::before` / `body::after`.
  These, unlike the older rows, skip `_vendored/`: the `vendored` lens owns it.
  - **checkboxes** — a checkbox control must be skinned off the browser's
    own tick (`appearance: none`), per design.md's Checkbox -> shadcn
    `checkbox` mapping. A real `<input type=checkbox>` is the shadcn
    substrate, not the violation; a selector *string* in JS
    (`input:not([type="checkbox"])`) is not a control at all (#843). WARN
    when a skin exists but cannot be attributed to the checkbox. Whether a
    given boolean should have been the switch instead is judgment — step 4,
    not the grep.
  - **disclosure closed-box** — the closed-box trio (52px / `0 14px` /
    open divider).
  - **dialog** — native `<dialog>` vs hand-rolled overlay.
  - **nav contract** — the nav-contract signals (`body:has(dialog[open])`
    hide, `100dvh`, safe-area, and the installed-app bar anchor: a `.tabs`
    rule with `100lvh` and `bottom: auto` under `display-mode: standalone`.
    A nav missing the anchor caps at WARN even when every grep signal
    passes, and the superseded fixed-inset `.app` scroller is a WARN that
    reports drift). Folds in **nav-nesting**: `<nav class="tabs">`
    found as a DOM descendant of `<main class="app">` instead of a `<body>`
    sibling always FAILs on its own (home-automation#232/app-launcher#369).
  - **status-bar style** — `apple-mobile-web-app-status-bar-style` is
    `black-translucent` on every `index.html`; `default` or a missing tag
    WARNs.
  - **icon sizes** — icon px sizes vs the spec's `icons.size` steps
    (spec-driven — the allowed set is parsed from the spec, not hardcoded).
  - **viewport zoom lock** — `user-scalable=no` + `maximum-scale=1` +
    `viewport-fit=auto` on every `index.html`; PWAs are never
    pinch-zoomable (fleet-config#296). `viewport-fit=cover` or a missing
    value WARNs.
  - **button-tier vocabulary** — hardcoded button fills and a filled
    "ghost" FAIL; a solid accent outside the primary class and a tint
    without accent text WARN — the tiers live in design.md `components`
    (#296). App-authored CSS only (#940 — Leaflet's popup close button is
    Leaflet's tier choice, not the adopting app's).
  - **button-busy** — a button rule keyed on its own in-flight state class
    (`.loading`, `.busy`, `.working`, `.pending`, `.in-flight`, with an
    `is-`/`btn-`/`button-` prefix) WARNs with `file:line`: a slow action's
    busy look is `aria-busy="true"` from the vendored `button/` (set by
    `runBusy`), never a per-app class (#2236, project-scaffolding#959).
    App-authored CSS only; a rule that also names `aria-busy` is not a hit.
    WARN, never FAIL, while each app migrates.
  - **user-selectable theme** — pre-paint `data-theme` boot script in
    `<head>` + a persisted `.theme` localStorage toggle; either missing
    FAILs. A missing or spec-drifted scheme-gated `theme-color` meta pair
    WARNs, compared against the two specs' `canvas` (spec-driven, #290).
  - **text-size** — the zoom-lock escape: a pre-paint `html[data-textsize]`
    stamp read from a `.textsize` localStorage key in `<head>`, plus a
    persisted control that writes it (a literal key or a named constant).
    Any part missing WARNs, never FAILs, while apps adopt it one by one
    (#967).
  - **range-tab** — `range-tab` is retired for `segmented`: any
    `.range-tab(s)` class in app-authored markup, JS or CSS WARNs with
    `file:line` and "use segmented"; the `_vendored/` copy and comments are
    not hits. WARN, never FAIL, while each app migrates in its own issue
    (#1407).
  - **icon-set** — emoji glyphs in rendered markup text or JS UI-copy
    strings: FAIL when no vendored Lucide sprite is adopted, WARN when
    emoji sit alongside an adopted sprite — one icon set, never
    hand-drawn/mixed (#284). Comments (#394), JS regex literals, and
    third-party `vendor/` bundles are not rendered text and are excluded —
    a char class matching glyphs coming *in* off a terminal draws none, and
    a vendored bundle's glyph table isn't the adopting app's icon choice
    (#416). The arguments of `console.*` calls are excluded too: only a
    developer sees them.
  - **app-icon-family** — an installable PWA must adopt
    `project-scaffolding`'s `brand_gen.render_set`, commit the spec-named
    Apple 180 / regular 192+512 / separate maskable 512 / favicon assets,
    link Apple touch + favicon from `index.html`, and keep `any` and
    `maskable` as distinct manifest purposes (#369).
  - **chevron-placement** — a disclosure `<summary>` whose chevron
    glyph/icon sits before its title text; the fleet contract pins it
    right (#284/app-launcher#362).
  - **row-height-scale** — fixed `height`/`min-height` literals on
    row/action-rail selectors outside the spec's `rows` 3-step scale
    (44px/52px/60px by default, spec-driven) WARN (#284/app-launcher#365).
    Row **containers** only — the rule is about the repeating box, so the
    rightmost compound has to be the row itself (`.trow`, `.link-row`,
    `.rows`, `.action-rail`). A part *inside* a row (`.trow-status`,
    `.trow-check`) carries its own size and is not a finding (#843). A
    truncated stray list says how many values it left out.
  - **editor-modal contract** — design.md `modal` component (#307),
    applied to every `<dialog>` that contains a real editable field
    (`input`/`select`/`textarea`); a `<form>` wrapper is **not** required
    (#342: home-automation#409's JS-managed editors carry bare fields and
    a plain `type="button"` Save; a field-less alert/results dialog stays
    NA). Sub-checks:
    - `modal-unstyled-rows` — a row class, e.g. `label.stacked`, used
      inside a dialog but only ever styled under some other, unrelated
      ancestor scope (the app-launcher#70 root cause, where `.stacked`
      was styled only under `.settings-card`).
    - `modal-raw-fieldset` — a `<fieldset>`/`<legend>` with zero authored
      CSS (a raw browser legend box instead of a titled plain section).
    - `modal-header` — a titled dialog with no square × close button, or
      a footer "Cancel" button standing in its place. A footer Cancel is one
      inside a `<footer>` or actions/footer container with no control after
      it; an inline Cancel in a body row is not one.
    - `modal-footer` — more than one always-visible footer action, or a
      sole primary that isn't the full-width solid-accent recipe.
    - `modal-top-anchor` — no `max-height` + internal scroll, so a tall
      form jumps vertically as conditional rows toggle.
  - **mobile interaction contracts** — four checks promoted from
    home-automation#409 (#342 — all conservative static views of
    design.md's Async data & feedback / Touch targets / Charts sections):
    - **hit-target** — spec-driven from `components.hit-target.min`
      (44px): a fixed-size compact interactive rule below the floor with
      no `::before` hit-area expansion on its own class and no
      co-applied expansion utility in the markup WARNs; NA when the spec
      lacks the token or the app authors no compact fixed-size controls.
      App-authored surfaces only (#940 — a bundled library's control
      chrome can't be widened in the app that vendored it).
    - **hit-target-axis** (opt-in) — the same floor on one axis: a control
      rule with a `min-height`, `min-width` or single fixed `height` /
      `width` below it, and no hit-area expansion, WARNs. A rule authoring
      both `width` and `height` stays `hit-target`'s.
    - **chart-tick-budget** — Chart.js present with no authored
      `maxTicksLimit`/`autoSkip` WARNs (phone x-axes collide); NA with no
      Chart.js.
    - **chart-noncolor-cue** — ≥2 colour-assigned datasets with no
      `borderDash`/`pointStyle`/`fill` second channel WARN (colour must
      never be the only series cue); NA for single-series apps.
    - **async-lifecycle** — literal `data-state` values checked against
      the canonical `loading/ready/empty/stale/error` vocabulary;
      shadcn-style interaction states like `open`/`closed` are a
      different channel and exempt; non-canonical lifecycle synonyms
      WARN, and lifecycle states with no `role="status"` live region WARN
      (the region counts whether it is declared in markup or set from JS
      — `setAttribute('role', 'status')`, `el.role = 'status'` — since a
      JS-rendered drawer is exactly the surface this contract is for and
      the check already reads `dataset.state` the same way, #416); NA
      when the app never uses `data-state`.
  - **audit-promoted checks** — five static views of the 2026-09-21
    rendered audit (#969). Every one WARNs and never FAILs, because the
    apps they flag fix them in their own lanes:
    - **form-font-inherit** — no global `font: inherit` (or
      `font-family: inherit`) on bare `button`, `input`, `select` and
      `textarea`, so controls render in the UA font (Arial on Windows
      Chrome). Vendored CSS counts, since the scaffold base ships the rule
      (project-scaffolding#266). A scoped `.card button` is not the reset.
    - **uppercase-role** — `text-transform: uppercase` on any selector that
      is not a caps role the spec makes legal. The allowed roles are read from
      the spec (`typography.*.textTransform`, today none). App-authored CSS
      only.
    - **overline-caps** — an `overline` list group header still set in
      capitals; the role is sentence case. Opt-in: it reports `OPT-IN` until
      the repo's `switch_on` names it.
    - **type-style** — a size, line height or weight that is no text style of
      the spec (design.md Typography). Sizes come from stylesheets, `font`
      shorthands, `var()` chains, inline `style` attributes and JavaScript;
      `em` and `%` fail, except the Text size root steps and the code chip's
      `components.code-inline.fontSize` on a code selector. A rule that sets a
      size takes its line height from that style's token (`1` on an icon box and
      `normal` on a form control pass); weight 700 under 22px fails. A value
      that cannot be read is a finding. Projected slides are left out only
      through `[design] slide_styles` in `.fleet.toml`; one line takes
      `type-style-exempt: <reason>`. Opt-in.
    - **spacing-step** — a `px` or `rem` typed into `padding`, `margin`, `gap`
      or a longhand that is no `spacing.*` step, `0` or a 1px hairline, and not
      a component value design.md names, on that component. One row per
      stylesheet names each stray value with its count (`10pxx3`, whole px), so
      a baseline can only shrink. One line takes `spacing-step-exempt: <reason>`.
      Opt-in.
    - **color-role** — a colour role outside the job the spec's table gives it
      (design.md Colour roles): a role with no `text` on `color` (a surface or
      border colour, a status base where its `-text` twin belongs), a role with
      no `background` behind words (a rule that sets `color` too), and
      `fg-muted` words on a ground under 4.5:1 in either theme. `var()` chains
      are followed; a `color-mix()` is a new colour. Left out: icons, dots,
      rings and masks, a background with no words, borders, outlines, `fill`,
      `stroke`, and the contrast of a disabled control. One line takes
      `color-role-exempt: <reason>`. Opt-in.
    - **break-all** — `word-break: break-all` on a selector that is not a
      path, hash, URL or code string. Names want `overflow-wrap: anywhere`.
    - **glyph-icons** — arrow (U+2190–21FF) and geometric-shape
      (U+25A0–25FF) characters and the kebab (U+22EE) drawn as icons in rendered markup or JS UI
      strings. Same comment, regex-literal, `console.*` and `vendor/` exclusions as
      `icon-set`; the ranges don't overlap its emoji scan.
    - **spec-contrast** — every `components.<name>` text/background pair in
      the spec, composited over `card`, per theme, computed from the spec
      alone. It flags the spec (fleet-config), not the app, and PASSes since
      #963.
  - **rendered-leg** — PASS when the repo has the shared rendered-geometry
    helper (`tests/e2e/_geometry.py`, project-scaffolding#157), WARN
    `rendered leg unmeasured` when it doesn't. A static `hit-target` PASS
    once sat beside 33–39px rendered heights, so the missing harness now
    shows in the contract counts, not only in this prose (#969).
  - **vendored-tokens** — every CSS component the app declares in its
    `.fleet.toml` `[vendored]` table reads only tokens the app defines
    (#1290). The token list is the component's own `var(--x)` reads, so it
    cannot drift from the code. A definition counts anywhere the app ships:
    a stylesheet (the component's own included), an inline `style`, or a JS
    `setProperty`. FAIL names an undefined token read with no fallback
    (`--icon-inline` collapses the icon-button glyph to zero); WARN names
    one the component falls back on, with the fallback value. A nested
    `var()` inside a fallback counts only when the outer token is
    undefined. A token the README documents as optional is exempt: its
    "Required design tokens" row says "optional" (#1301), or a prose line
    calls it a per-context knob (`--icon-btn-box`). A row that only names a
    fallback is not optional. The README's "Required design tokens"
    table is a cross-check only: a token the CSS reads but the table omits
    is noted in the detail for a fix upstream in project-scaffolding, and
    never changes the status. NA when nothing is declared; an unreadable
    `.fleet.toml` FAILs.
  - **page-foot** — every web app mounts the one vendored build footer from
    project-scaffolding's `_vendored/page-foot`, and carries no private build
    line. WARN `no _vendored/page-foot` while an app has not adopted it (the
    detail adds the `file:line` of a hand-rolled `Build: …` line when one
    exists), and WARN when the component is vendored but never mounted
    (`<footer class="page-foot">`) or never filled by `buildReadoutText()`.
    FAIL when a hand-rolled build line, a private `fmtBuildTime`, or a second
    `page-foot` element sits beside the vendored footer: adopting the
    component means deleting the private copy. A `'Build: unknown'` fallback
    written into the vendored element is not a second line. App-authored
    HTML/JS only: comments, the `_vendored/page-foot/` copy and third-party
    `vendor/` bundles are not hits. NA without an `index.html`. WARN, not FAIL,
    for a missing footer follows the other adoption contracts (text-size,
    range-tab): the weekly sweep reports it per app without a FAIL flood while
    each app adopts in its own issue.
  - **color-scheme-theme** — `color-scheme` resolves from the chosen
    `data-theme`, not the OS (design.md Colors, theme switching). FAIL when the
    app declares `color-scheme` but a theme has no rule of its own: each of
    `light` and `dark` needs a `[data-theme="<theme>"]` rule whose value is
    exactly that scheme (`:root[data-theme="dark"] { color-scheme: dark; }`,
    or a per-element rule such as `[data-theme="dark"] select`), or a bare
    single-scheme `:root { color-scheme: light; }` for the theme it names. A
    rule inside `@media (prefers-color-scheme)` follows the OS again and never
    counts. The detail names the missing rules; the vendored
    `color-scheme/color-scheme.css` (or `base/base.css`) ships all three and passes. NA when no `color-scheme` is declared. Reads
    app-authored CSS plus inline `<style>` blocks.
  - **dark-fill-token / dark-fill-selector / dark-track-fill** — in the dark
    palette a control, chip or badge fill is lighter than the card it sits on
    (design.md Colors, dark); a fill below the card reads as a hole in it. Dark
    custom properties resolve through `var()` chains (a dark override, else the
    light `:root` value) and `color-mix()` tints, then each fill is composited
    over the dark `--card` and compared by relative luminance. Only theme-root
    declarations count, so a component redeclaring `--card` for its own subtree
    does not move the card. **dark-fill-token** FAILs when `--input-bg` or
    `--card-2` resolves darker than `--card`. **dark-fill-selector** FAILs for
    a rule whose rightmost compound is `button`, `input`, `select`, `textarea`,
    `.chip`, `.pill`, `.badge`, `.button` or `.button-*` and whose `background`
    resolves darker than `--card`; the last such background per selector wins,
    a dark-scoped rule folds onto the bare selector it overrides, and a
    light-only rule or one with a pseudo-class or pseudo-element is skipped.
    **dark-track-fill** applies the same test to `meter`, `track` and `progress`
    selectors as a WARN, because a recessed track can be intentional. A
    background that cannot be resolved statically is a WARN of its own, never a
    PASS. `currentColor` resolves to the dark `--ink`/`--fg`/`--text` token. NA
    without a dark palette or a resolvable dark `--card`. Reads app-authored
    CSS only. A deliberate recess goes in `[[design.accepted]]`; the row lists
    every hit, so an entry pins that whole detail.
  - **palette-role** — every custom property that holds a colour, in either
    theme, leads to the palette (design.md Colors): a role's own property with
    the spec's value (or its `-p3` twin), a `var()` chain ending at one, or a
    `color-mix()` or relative colour over one. A mix may add only black, white
    or `transparent` to its roles. Each definition is judged where it is
    written, so a chain that ends off the palette is reported once, at its end.
    One row per stylesheet, naming each stray and no total. Shadows, strings
    and `url()` are not judged; `_vendored/` and third-party `vendor/` files
    lend their names but are not judged. A property set only from JS cannot be
    resolved, so a mix over it is reported. Exception: a comment
    `palette-role-exempt: <reason>` on the definition's line or the line above
    (`design_lint/exemptions.py`); a marker with no reason is reported itself.
  - **shadow-layer** — a `box-shadow`, `text-shadow` or `drop-shadow()` is one
    of `--shadow`, `--tabbar-shadow` or `--segment-shadow`, on a selector that
    names a floating component (design.md Elevation & Depth; the word list is
    `FLOATING_WORDS` in `contracts/shadows.py`). A zero-blur layer is a drawn
    line (a ring, an inset boundary) and passes. A shadow declaration, token or
    fallback in pure black is reported. One row per stylesheet, naming each
    stray and no total; `_vendored/` and third-party `vendor/` files are not
    judged. Which layer really floats is left to the rendered review.
    Exception: a comment `shadow-layer-exempt: <reason>`.
  - **decorative-gradient** — a gradient that blends two visible colours. It
    passes inside a `mask`, when only one colour shows (the rest `transparent`,
    the page ground or the same colour at another alpha) and when every change
    of colour is a hard stop. Stylesheets only: a gradient built in JavaScript
    or an HTML `style` attribute is not read.
    Exception: a comment `decorative-gradient-exempt: <reason>`.
  - **tint-mix** — a palette colour mixed with `transparent` or a surface
    (`color-mix()`, or a relative colour with an alpha) used as a fill is
    `accent-soft`'s percentage; on a hairline the two accent-border ones also
    pass; anything else is a mix named under the spec's `mixes:`. Every number
    is read from the spec. Text colours, surface translucency and percentages
    inside a gradient are not tints. A custom property is read by its name
    (`border`/`line`/`ring` is a hairline, `text`/`ink`/`label`/`fg` is text).
    Exception: a comment `tint-mix-exempt: <reason>`.
  - **radius-role** — a `border-radius` value or corner longhand that is not a
    radius token (or a variable or `calc()` over one), `0`, `50%` or a CSS-wide
    keyword; on `.card`, `.chip`, `.settings-group`, `.code-inline` and a bare
    `button`/`input`/`select`/`textarea`, a token of another role. The prompt
    bubble's literal corner is read from `chat-turn.promptRounded`.
    Exception: a comment `radius-role-exempt: <reason>`.
  - **accent-stripe** — one rule with a radius that draws exactly one side
    (left, right, the logical pair or top) 2px or wider in an accent, status
    or tile colour, as a border or an unblurred inset shadow. `var()` chains
    are followed. Neutral lines and circles (a spinner) pass. Not read: a bar
    drawn by a `::before` box, a radius or width set in another rule, and a
    name the stylesheets never define; the rendered review judges those.
    Exception: a comment `accent-stripe-exempt: <reason>`.
  - **padded-counter** — `decimal-leading-zero` in CSS, or markup or
    JavaScript text that is only `01` to `09`. Not counted: `option`, `time`,
    `code`, `pre`, `kbd`, `samp`, SVG chart labels, a number touching `:`, `/`
    or `-`, and padding done in JavaScript (`padStart`).
    Exception: a comment `padded-counter-exempt: <reason>`.
  - **js-color-literal** — a colour literal in an app-authored script (inline
    `<script>` blocks included) or in an inline `style` attribute. `rgb()`,
    `hsl()`, `oklch()` and their kin with a number first are colours wherever
    they are written; a bare hex counts only as CSS or SVG text inside a string,
    or where a key, variable, call or sibling `--token` string names a colour,
    so `#add`, `#3446` and `/page#abc` pass. Comments, `vendor/`, `_vendored/`
    and colours derived from a token are not judged. One row per file, naming
    each literal and no total. Not checked: CSS named colours, a hex held under
    a name that says nothing about colour (`const c = '#fff'`), SVG paint
    attributes and `theme-color` in HTML, and a literal assembled from parts.
    Exception: a comment `js-color-literal-exempt: <reason>`; above a
    declaration it covers the whole object or array.
  - **settings-markup** — an app that vendors `settings-group` FAILs when its
    own HTML and JavaScript have no `settings-page` shell or no
    `settings-group-label`, or build a group header another way: a heading or
    an overline directly above or first inside a `settings-group`, an overline
    inside the `settings-page` dialog, or a `settings-*overline` class. A
    heading in a detail sheet (any other dialog) is not judged. NA when the
    component is not vendored. Not opt-in: it counts in every app.
  - **vendored-class-override** — an app rule that restyles a vendored
    component's own class everywhere: every class in the selector belongs to
    the component and a real property is set. The class list is read from the
    app's `_vendored/` CSS. Not counted: a custom property, a rule scoped by an
    app class or an id, one component placed inside another, a state or an
    element type the component does not style, and a byte-exact second copy.
    Exception: a comment `vendored-class-override-exempt: <reason>`.
  - **`OPT-IN`** — a finding of a contract that counts only where the repo's
    `[design_lint_ratchet] switch_on` names it (`design_lint/opt_in.py`;
    `palette-role`, `shadow-layer`, `decorative-gradient`, `tint-mix`,
    `radius-role`, `accent-stripe`, `padded-counter`, `overline-caps`,
    `js-color-literal`, `type-style`, `hit-target-axis`, `color-role`, `spacing-step` and `vendored-class-override`). The status it would have is in `raised_status`.
    `filing` never lists it: until a repo switches the contract on, the finding
    is reported and not filed.
  - **`ACCEPTED`** — a WARN/FAIL a repo already examined and accepted, via a
    `[[design.accepted]]` entry in its own `.fleet.toml` (schema:
    `architecture/README.md`, fleet-config#836). The row keeps the original
    detail plus `accepted.raised_status`, `reason`, `record`, and `verified`
    (what the declared assertion proved this run). It matches only the exact
    check + target + detail it accepted, `path:line` numbers aside (an entry with no `target` matches
    only a repo-level finding, and its detail only when it names one), and its assertion is re-run each
    time: if that fails or can't be established, the row comes back as
    WARN/FAIL with the reason appended. **`accepted-exception` WARN** rows
    report a declaration that is malformed or matched nothing. That is a real
    finding: the repo must fix or remove the declaration.
- **`vendored`** — byte-hash comparison of the app's
  `_vendored/<component>/` copies against project-scaffolding's canonical
  files: `IDENTICAL` / `FORKED` (the vendor-verbatim rule broken — always a
  finding) / `NOT_ADOPTED` (informational; adoption is rollout work, not
  drift). `icons-sprite.html` is compared **per `<symbol id>`**, not
  whole-file — the icons component sanctions per-app trimming, so a subset
  whose kept symbols are byte-identical reports `IDENTICAL (trimmed)`, never
  a false `FORKED` (#284). Each component also carries **`copy_state`**, one
  entry per differing file: `state` is `behind` (some committed scaffold
  version, waiting for a re-vendor), `edited` (none ever was), `deleted` (the
  app's history holds it) or `unconfirmed` (with `why`), beside the scaffold
  `ref`, the app `path` and, when edited, the content `digest`.
  project-scaffolding's design lint gate stage reads this instead of judging
  for itself.
- **`siblings`** — top-level JS definitions with the same name in ≥2 files
  (the 7×-duplicated `schedule(ms)` of home-automation#369). Detection is
  mechanical; *which variant is canonical* is step 4c.
- **`filing`** (`all` only) — what to file from `contracts` and `vendored`:
  `gate` (`blocks` / `off` / `unknown`) with its `reason`, the `contracts` rows,
  and `vendored` rows of `component`, `file` and `why`. `gate` is `blocks` when
  the repo enables `[design_lint_ratchet]`, a design spec applies to it on this
  surface and its baseline exists. Then only what that stage lets through is
  listed: `spec-contrast` and `accepted-exception` rows, copies only `behind` the
  scaffold and `declared-fork` copies; `unconfirmed: …` is a copy whose history
  could not be read. Findings already in the repo's baseline are not listed
  either; the lens sections and the baseline file show them. With `off` or
  `unknown` it lists every WARN/FAIL row and every `FORKED` or `MISSING` file.
  `vendored_error` means the copies were not compared.

## Web-page surface (`--surface web-page`)

A public static site is linted against `design.web.md`. The JSON gains `surface` and `spec` keys, and three sections change:

- **`tokens`** — `required` (the token names in `design.web.md` section 2), `present` (name, value, line), `missing`, and `floors` (`--control` against `targets.control`). Values are the site's brand and are never graded; every `missing` name is a candidate finding.
- **`contracts`** — the web-page set, ids prefixed `web-`: `web-focus-visible`, `web-reduced-motion`, `web-header` (no `backdrop-filter`, `filter` or `transform` on the header), `web-header-current`, `web-phone-menu`, `web-sections-container`, `web-no-shadow`, `web-no-gradient`, `web-card`, `web-carousel`, `web-footer`, `web-image-roles` (no `minmax(0, <px>) 1fr` track) and `web-image-dimensions`. A component the site does not use is `NA`. No PWA contract runs.
- **`vendored`** compares the site's `static/_vendored/<component>/` copies against project-scaffolding's site set (`app/site/static/_vendored`, not the PWA set) and lists only the components the site vendors. A component whose file cannot be read reports `NOT_CONFIRMED`, and a `_vendored` folder sharing no component with the site set returns an `error` — neither is a pass. **`siblings`** drops a duplicate whose sites are byte-identical files (a committed build copy of the source).

`adoption` is unchanged.
