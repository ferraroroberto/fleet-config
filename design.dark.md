---
name: Fleet
version: alpha
description: >
  The shared visual identity, navigation, and interaction language for the
  automation fleet's web apps (FastAPI + static PWA). This is the Dark theme —
  the same token names as the Light theme with different values. The Light theme
  lives at `~/.claude/design.md`. True-black-ish canvas, elevated dark cards,
  one brighter blue accent, large radii, and the same floating bottom-tab pill.
  Streamlit POC spikes are exempt.
colors:   # hex values and mixes [lint: token-values]; P3 twins [review]
  canvas:        "#0d1117"   # page background (GitHub dark canvas)
  canvas-subtle: "#010409"   # inset / off-card surfaces (true black)
  card:          "#161b22"   # elevated card surface
  border:        "#30363d"   # default hairline
  border-muted:  "#21262d"   # quieter hairline (dividers inside a card) AND the control fill: text input, select, textarea, composer, labelled surface button, disabled button (fleet-config#1368, #1375)
  fg:            "#e6edf3"   # primary text
  fg-muted:      "#7d8590"   # secondary text
  accent:        "#2f81f7"   # links, focus ring, the base the accent derivatives mix from
  accent-fg:     "#ffffff"   # text/icon on an accent fill
  accent-fill:   "#1f6feb"   # solid primary fill (button-primary) — one step below accent so white text holds AA (4.63:1; accent gives 3.75)
  accent-text:   "#58a6ff"   # accent-coloured TEXT on an accent-soft tint (button-tint, nav-tab-active) — 5.63:1
  # accent derivatives — theme-independent color-mix over the per-theme accent (same strings as design.md)
  accent-soft:          "color-mix(in srgb, var(--accent) 16%, transparent)"   # tinted fill (button-tint)
  accent-border-soft:   "color-mix(in srgb, var(--accent) 24%, transparent)"   # hairline on a tinted fill
  accent-border-strong: "color-mix(in srgb, var(--accent) 28%, transparent)"   # hairline on a solid accent fill
  success:       "#3fb950"
  danger:        "#f85149"
  attention:     "#d29922"
  # status text on its own 16% tint — same role as design.md, brighter for dark
  success-text:   "#56d364"   # 6.90:1 on the success tint
  danger-text:    "#ff7b72"   # 5.70:1 on the danger tint
  attention-text: "#e3b341"   # 6.84:1 on the attention tint
  # neutral control surfaces
  control-border: "#6e7681"   # input/select boundary + switch off-track — 3.77:1 vs card (WCAG 1.4.11); card hairlines keep border
  neutral-soft:   "color-mix(in srgb, var(--fg-muted) 16%, transparent)"   # chip / filter-pill fill — replaces canvas-subtle (true black) inside a card
  # interaction states — a fill and the secondary text that stays readable on it (Interaction states)
  state-hover:          "#21262d"   # the one hover fill, and a row's or option's keyboard focus
  state-hover-muted:    "color-mix(in srgb, var(--fg) 12%, var(--fg-muted))"   # 4.81:1 on it
  state-pressed:        "#2a3038"   # one step past hover, while held
  state-pressed-muted:  "color-mix(in srgb, var(--fg) 25%, var(--fg-muted))"   # 4.97:1 on it
  state-selected:       "var(--accent-soft)"   # selected, and open: its detail is showing
  state-selected-muted: "color-mix(in srgb, var(--fg) 20%, var(--fg-muted))"   # 4.98:1 on it; accent-text also reads there
  # rounded-square icon-tile fills (Home-screen tiles) — the emphasis step, so a white glyph holds 4.6:1
  tile-green:    "#238636"
  tile-blue:     "#1f6feb"
  tile-purple:   "#8957e5"
  tile-orange:   "#bd561d"
  tile-yellow:   "#9e6a03"
  # wide-gamut (P3) twins — identical token family as design.md (Vercel convention).
  # A P3 display picks these up via `@media (color-gamut: p3)`; sRGB displays use the hex above.
  accent-p3:     "oklch(0.64 0.18 256)"
  accent-fill-p3: "oklch(0.57 0.21 260)"
  success-p3:    "oklch(0.72 0.18 150)"
  danger-p3:     "oklch(0.68 0.20 25)"
  attention-p3:  "oklch(0.77 0.13 85)"
  tile-green-p3:  "oklch(0.55 0.17 146)"
  tile-blue-p3:   "oklch(0.57 0.21 260)"
  tile-purple-p3: "oklch(0.58 0.23 296)"
  tile-orange-p3: "oklch(0.57 0.17 45)"
  tile-yellow-p3: "oklch(0.57 0.13 75)"
typography:   # sizes, new or outgoing [lint: token-values, font-scale]; weights and line heights [lint: type-style]; case [review]
  heading-xl: { fontSizeOutgoing: 2rem }   # retired from app screens: no new use; accepted until the Apple text-style rollout closes
  heading-lg: { fontFamily: "system-ui, sans-serif", fontSize: 1.375rem,  fontWeight: 700, lineHeight: 1.2727, fontSizeOutgoing: 1.5rem }   # 22/28, Title 2: dialog titles and every big number
  heading-md: { fontFamily: "system-ui, sans-serif", fontSize: 1.25rem,   fontWeight: 600, lineHeight: 1.25 }   # 20/25, Title 3: section and group titles
  headline:   { fontFamily: "system-ui, sans-serif", fontSize: 1.0625rem, fontWeight: 600, lineHeight: 1.2941, fontSizeOutgoing: 1rem }   # 17/22, Headline: row and card titles
  body:       { fontFamily: "system-ui, sans-serif", fontSize: 1.0625rem, fontWeight: 400, lineHeight: 1.2941, fontSizeOutgoing: 1rem }   # 17/22, Body
  body-sm:    { fontFamily: "system-ui, sans-serif", fontSize: 0.9375rem, fontWeight: 400, lineHeight: 1.3333, fontSizeOutgoing: 0.875rem }   # 15/20, Subheadline: every secondary line (paths, status, "last run", row meta, helper copy)
  label:      { fontFamily: "system-ui, sans-serif", fontSize: 0.9375rem, fontWeight: 600, lineHeight: 1.3333, fontSizeOutgoing: 0.875rem }   # 15/20, Subheadline: field and control labels, button text
  overline:   { fontFamily: "system-ui, sans-serif", fontSize: 0.9375rem, fontWeight: 600, lineHeight: 1.3333, fontSizeOutgoing: 0.875rem }   # 15/20, Subheadline, in fg-muted: list group headers only (date groups), in sentence case with no added tracking; never a Settings group label (that is `settings-group.label*`)
  footnote:   { fontFamily: "system-ui, sans-serif", fontSize: 0.8125rem, fontWeight: 400, lineHeight: 1.3846 }   # 13/18, Footnote: mono code only (a listing, and inline code inside 15px text)
  caption:    { fontFamily: "system-ui, sans-serif", fontSize: 0.75rem,   fontWeight: 600, lineHeight: 1.3333 }   # 12/16, Caption 1: chips, badges and timestamps only
  tab-label:  { fontFamily: "system-ui, sans-serif", fontSize: 0.75rem,   fontWeight: 600, lineHeight: 1.3333, fontSizeOutgoing: 0.6875rem }   # 12/16, Caption 1: the nav tabs' labels
rounded:   # [lint: token-values]
  sm:   8px
  md:   12px
  lg:   16px
  pill: 9999px
  nav:  30px      # the floating bottom-tab bar
  group: 20px     # a settings group on the full Settings page
  code: 6px       # inline code and file chips, which sit inside a line of text
spacing:   # [lint: token-values]
  xs: 4px
  sm: 8px
  md: 16px
  lg: 24px
  xl: 32px
  gutter: 12px    # uniform gap between cards/tiles and from the page edges
rows:   # [lint: row-height-scale]
  sm: 44px        # compact row (inline control lockstep) — structural, identical to Light
  md: 52px        # standard list-row / disclosure closed height
  lg: 60px        # spacious row — meta line + action rail
components:
  card:           { backgroundColor: "{colors.card}", textColor: "{colors.fg}", rounded: "{rounded.lg}", padding: "{spacing.md}" }   # [review]
  button-primary: { backgroundColor: "{colors.accent-fill}", textColor: "{colors.accent-fg}", borderColor: "{colors.accent-border-strong}", rounded: "{rounded.md}", typography: "{typography.label}", height: 48px }   # · token fill [lint: button-tiers]; the rest [review]
  button-tint:     { backgroundColor: "{colors.accent-soft}", textColor: "{colors.accent-text}", borderColor: "{colors.accent-border-soft}", rounded: "{rounded.md}", fontWeight: 600, height: 48px }   # secondary emphasis — structural, identical to Light (see design.md) · token fill and accent text [lint: button-tiers]; the rest [review]
  button-ghost:    { backgroundColor: transparent, borderColor: "{colors.border}", textColor: "{colors.fg-muted}", rounded: "{rounded.md}" }   # ghost = TRANSPARENT fill on a hairline border — structural, identical to Light · transparent fill [lint: button-tiers]; the rest [review]
  button-surface:  { backgroundColor: "{colors.border-muted}", borderColor: "{colors.border}", textColor: "{colors.fg}", rounded: "{rounded.md}", height: "{components.control.height}" }   # LABELLED utility/toolbar button at the control height — a glyph-only control is the icon-button; dark fill is the control fill (border-muted #21262d), not true black, and the label is fg (12.88:1; fg-muted would be 4.08:1) (fleet-config#1375) · token fill [lint: button-tiers]; the rest [review]
  button-disabled: { backgroundColor: "{colors.border-muted}", borderColor: "{colors.border}", textColor: "{colors.fg-muted}" }   # ONE disabled recipe for every tier, both themes (home-automation#362); dark fill is the control fill (border-muted #21262d), not true black (fleet-config#1368) [review]
  button-size:    { height: "{components.control.height}", paddingBlock: "{spacing.sm}", paddingInline: "{spacing.gutter}", heightLg: 48px, paddingBlockLg: "{spacing.gutter}", paddingInlineLg: "{spacing.md}" }   # structural, identical to Light (see design.md) [review]
  icon-button:    { backgroundColor: transparent, borderColor: transparent, shadow: none, textColor: "{colors.fg-muted}", hoverColor: "{colors.fg}", pressedColor: "{colors.accent-text}", glyph: "{icons.size.inline}", target: "{components.hit-target.min}" }   # a glyph on nothing — structural, identical to Light (see design.md) · unpainted header toggles and close [lint: icon-button-unpainted]; the rest [review]
  control:        { height: 36px, rounded: "{rounded.md}", backgroundColor: "{colors.border-muted}", borderColor: "{colors.control-border}", textColor: "{colors.fg}" }   # shared height for inline select / input so a row of controls lines up; dark fill is border-muted (#21262d), the same value as the disabled button, never canvas-subtle (fleet-config#1368) · height and dark fill [lint: token-values, dark-fill-token]; the rest [review]
  switch:         { width: 44px, height: 26px, rounded: "{rounded.pill}", thumbSize: 20px, trackOff: "{colors.control-border}", trackOn: "{colors.accent-fill}", thumbColor: "{colors.accent-fg}" }   # shadcn Switch — no text label; on = the app's accent (fleet-config#1200), never green · on-track [lint: switch-on-accent]; the rest [review]
  nav-bar:        { backgroundColor: "{colors.card}", rounded: "{rounded.nav}", height: 61px, margin: 21px, maxTabs: 5 }   # · maxTabs [lint: nav-tabs]; the rest [review]
  nav-glass:      { tabbarBg: "rgba(42,45,52,0.55)", tabbarBorder: "rgba(255,255,255,0.14)", tabbarPill: "rgba(255,255,255,0.14)" }   # the bar's clear glass: tint, rim, active capsule (Navigation contract) [lint: palette-role]
  elevation:      { shadow: "0 8px 24px rgba(1,4,9,0.6)", tabbarShadow: "0 10px 30px -6px rgba(1,4,9,0.6)", segmentShadow: "0 1px 3px rgba(1,4,9,0.6)" }   # the three shadow tokens (Elevation & Depth); tinted, never pure black [lint: shadow-layer]
  nav-tab:        { textColor: "{colors.fg-muted}", rounded: "{rounded.pill}", height: 53px }   # [review]
  nav-tab-active: { backgroundColor: "{colors.accent-soft}", borderColor: "{colors.accent-border-soft}", textColor: "{colors.accent-text}" }   # accent-soft tint, not canvas-subtle — the inset surface (true black here) reads as a black hole (project-scaffolding#159) [review]
  chip:           { backgroundColor: "{colors.neutral-soft}", textColor: "{colors.fg}", rounded: "{rounded.pill}", padding: "2px {spacing.sm}", typography: "{typography.caption}" }   # neutral chip / filter pill — structural, identical to Light (see design.md) [review]
  reference-pill: { backgroundColor: "{colors.accent-soft}", textColor: "{colors.accent-text}", borderColor: "{colors.accent-border-soft}", rounded: "{rounded.pill}", padding: "{components.chip.padding}", typography: "{components.chip.typography}" }   # a link to something openable — structural, identical to Light (see design.md) [review]
  code-inline:    { backgroundColor: "{colors.neutral-soft}", textColor: "{colors.fg}", rounded: "{rounded.code}", padding: "1px 6px", fontFamily: mono, fontSize: 0.875em }   # structural, identical to Light (see design.md) [review]
  file-chip:      { backgroundColor: "{colors.accent-soft}", textColor: "{colors.accent-text}", borderColor: "{colors.accent-border-soft}", rounded: "{components.code-inline.rounded}", padding: "0 5px", fontFamily: mono, fontSize: "{components.code-inline.fontSize}", glyph: file }   # structural, identical to Light (see design.md) [review]
  code-listing:   { backgroundColor: "{colors.card}", borderColor: "{colors.border}", rounded: "{rounded.md}", fontFamily: mono, fontSize: "{typography.footnote.fontSize}", lineHeight: "{typography.footnote.lineHeight}", header: "{typography.caption}", headerColor: "{colors.fg-muted}", headerMinHeight: "{components.hit-target.min}" }   # structural, identical to Light (see design.md) [review]
  chat-turn:      { promptFill: "{colors.accent-soft}", promptBorder: "{colors.accent-border-soft}", promptText: "{colors.fg}", promptMaxWidth: "min(85%, 560px)", promptRounded: "{rounded.lg} {rounded.lg} 4px {rounded.lg}", headerMinHeight: "{rows.sm}", stepLineMinHeight: "{rows.sm}", stepLine: "{typography.body-sm}", stepLineColor: "{colors.fg-muted}", partsGap: 12px }   # structural, identical to Light (see design.md) [review]
  disclosure:     { align: left, chevron: right, closedHeight: 52px, summaryPadding: "0 14px", bodyPadding: "12px 14px 14px" }   # collapsible details/summary header — structural, identical to Light (see design.md) · closed box and chevron [lint: disclosure-box, chevron-placement]; the rest [review]
  modal:          { rounded: "{rounded.lg}", closeSize: 34px, rowPadding: "12px 0", primaryButton: "{components.button-primary}" }   # editor <dialog> — structural, identical to Light (see design.md) · close button and primary [lint: modal-header, modal-footer]; the rest [review]
  list-row:       { rowPadding: "{components.modal.rowPadding}", divider: "{colors.border-muted}" }   # repeating entries inside a card — structural, identical to Light (see design.md) [review]
  scrollbar:      { width: 6px, track: transparent, thumbColor: "color-mix(in srgb, var(--fg-muted) 35%, transparent)", hoverColor: "color-mix(in srgb, var(--fg-muted) 65%, transparent)", activeColor: "{colors.fg-muted}", rounded: "{rounded.pill}", inset: "{spacing.xs}", minThumb: "{components.hit-target.min}" }   # same mixes over the dark fg-muted; geometry identical to Light (see design.md) [review]
  settings-group: { pageInset: 20px, rounded: "{rounded.group}", border: none, contentPadding: "0 {spacing.md}", labelSize: "{typography.body-sm.fontSize}", labelWeight: 600, labelColor: "{colors.fg-muted}", labelCase: sentence }   # the full Settings page: inset groups — structural, identical to Light (see design.md) [review]
  action-row:     { minHeight: "{rows.md}", title: "{typography.headline}", titleWeight: 600, meta: "{typography.body-sm}", metaColor: "{colors.fg-muted}", leadingToggles: 1, trailingAccessories: 1, extraVisibleActions: 1, accessorySize: "{components.hit-target.min}", destructiveColor: "{colors.danger-text}", filterAboveRows: 12, filterHeight: 44px, filterBorder: "{colors.control-border}", filterSheetAt: 2 }   # tap the row = primary action — structural, identical to Light (see design.md) [review]
  empty-state:    { iconSize: "{icons.size.feature}", gap: "{spacing.sm}", padding: "{spacing.xl} {spacing.md}", actionMinWidth: 96px, textColor: "{colors.fg-muted}" }   # icon + one-line reason + optional action, centered [review]
  icon-tile:      { rounded: "{rounded.md}", iconSize: "{icons.size.feature}", iconColor: "{colors.accent-fg}" }   # Home-screen rounded-square — one tile-* fill, centered Lucide glyph [review]
  page-header:    { minHeight: "{rows.md}", padding: "0 14px", title: "{typography.headline}", titleWeight: 600, context: "{typography.body-sm}", contextColor: "{colors.fg-muted}", trailingActions: 2, statusReadout: 1, actionSize: "{components.hit-target.min}" }   # every pane's first element — structural, identical to Light (see design.md) [review]
  hit-target:     { min: 44px }   # minimum effective pointer-target square — structural, identical to Light (see design.md Touch targets) [lint: hit-target]
  avatar:         { size: 36px, rounded: "{rounded.md}", backgroundColor: "{colors.neutral-soft}", glyph: "{icons.size.nav-tab}", badgeSize: 12px, badgeRing: "{colors.card}", badgeAlive: "{colors.success}", badgeDown: "{colors.danger}" }   # a row's leading squircle, alive/down badge — structural, identical to Light (see design.md) [review]
  meter:          { height: 6px, rounded: "{rounded.pill}", track: "{colors.neutral-soft}", fillUnderPace: "{colors.accent}", fillAheadOfPace: "{colors.attention}", fillCritical: "{colors.danger}", criticalAt: 90%, paceTick: 2px, allocationAttentionAt: 75% }   # a usage bar coloured by pace, an allocation bar by headroom — structural, identical to Light (see design.md) [review]
  segmented:      { height: "{components.control.height}", target: 44px, inset: 3px, rounded: "{rounded.md}", track: "{colors.neutral-soft}", selectedFill: "color-mix(in srgb, var(--fg-muted) 30%, var(--card))", label: "{colors.fg}" }   # structure identical to Light (see design.md); the selected fill is NOT card here: over a card the track is #262c34 and card #161b22 is darker, so card reads pressed in. 30% fg-muted over card = #353b43, a step above the track, fg on it 9.6:1 (fleet-config#1396) [review]
  history-mark:   { size: 6px, success: "{colors.fg-muted}", failure: "{colors.danger}", inFlight: "{colors.accent}", unconfirmed: "{colors.attention}", deferred: hollow, unknown: dash, dashHeight: 2px }   # structural, identical to Light (see design.md) [review]
  row-swipe:      { deadZone: 8px, axisRatio: 1.5, edgeGuard: 24px, paneWidth: 88px, restOpenAt: 44px, commitAt: 55%, flickVelocity: 0.5px/ms, flickDistance: 30%, leading: "{colors.accent}" }   # structural, identical to Light (see design.md) [review]
  row-menu:       { backgroundColor: "{colors.border-muted}", borderColor: "{colors.border}", rounded: "{rounded.md}", itemRounded: "{rounded.sm}", padding: "{spacing.xs}", minWidth: 200px, itemHeight: "{rows.sm}", itemTypography: "{typography.body}", itemWeight: 500, glyph: "{icons.size.inline}", textColor: "{colors.fg}", disabledColor: "{colors.fg-muted}", destructiveColor: "{colors.danger-text}", headerTypography: "{typography.body-sm}", headerColor: "{colors.fg}", viewportInset: "{spacing.sm}", aboveNavGap: "{spacing.sm}", anchorGap: 2px, zIndex: 200, hintColor: "{colors.fg}", columnGap: "{spacing.md}", maxColumns: 3 }   # two values differ: the surface is `border-muted` (#21262d), a step above the `card`, where light uses `canvas-subtle`, and `hintColor` is `fg`; everything else structural, identical to Light (see design.md) [review]
focus:            { outline: "2px solid {colors.accent}", offset: 2px }   # one tokenized :focus-visible ring app-wide — identical behavior to Light, brighter accent value; [lint: focus-visible-ring]
layout:                           # desktop placement (Layout) — theme-independent; measure [lint: desktop-measure]; wide layout [review]
  measure:     772px              # centered content column below the wide breakpoint
  wide:        1100px             # (min-width: 1100px) and (pointer: fine): left rail + master-detail
  rail:        80px               # wide-layout nav rail — icon over a short label, never icon-only
  list-pane:   1fr                # master-detail split: list : detail
  detail-pane: 1.5fr
text-size:                        # the user's zoom-lock escape (Layout, "Text size") — theme-independent; key and stamp [lint: text-size]; step values [review]
  key-suffix: ".textsize"         # localStorage key `<app>.textsize`, stamped pre-paint as html[data-textsize]
  small:   93.75%                 # root font-size per step; rem-based type scales, px geometry stays fixed
  default: 100%
  large:   112.5%
icons:   # sizes and set [lint: icon-sizes, icon-set]; grid and stroke [review]
  size:                           # theme-independent; the full icon spec (set/grid/stroke/license) is in design.md
    inline:  16px                 # inline with body text / row affordances
    title:   18px                 # section-title & disclosure leading glyph
    feature: 24px                 # empty-state, icon tiles, large standalone (== grid)
    nav-tab: 20px                 # bottom-nav tab glyph (--bottom-tabs-icon — phone-validated geometry, home-automation#118)
---

## Overview

The Dark theme of the Fleet identity — the same structure, radii, typography, and
navigation contract as the [Light theme](design.md), rendered on a near-black
canvas with elevated cards. The accent steps one notch brighter (`#2f81f7`) so it
holds contrast against the dark surface, while the solid primary fill
(`accent-fill`, `#1f6feb`) steps one notch darker so its white label holds AA. Everything in `design.md`'s prose applies
here unchanged except the surface/elevation notes below.

## Colors

Identical token names to the Light theme, different values. `canvas` is GitHub's
near-black (`#0d1117`); `canvas-subtle` drops to true black (`#010409`) for insets;
`card` is the one elevated surface (`#161b22`). One brighter blue accent does all
interactive emphasis; status colors signal state only; the five `tile-*` fills are
the only saturated surfaces. Every saturated color ships a `*-p3` `oklch()` twin
under the same token name — consume it behind `@media (color-gamut: p3)`. `[review]`

The fill-versus-text split in `design.md` (Colors) applies unchanged:
`*-text` for text on a tint, `accent-fill` for the solid primary,
`control-border` for input boundaries, `neutral-soft` + `fg` for chips. Dark
needs it most. A chip, text field, surface button or disabled button on `canvas-subtle`
(`#010409`) inside a `#161b22` card is the black hole this file already
rejects for the active tab; `[review]` fields, surface buttons and disabled buttons fill with
`border-muted` (`#21262d`) instead. `[lint: dark-fill-token, dark-fill-selector]`
The dark `tile-*` fills are GitHub's emphasis step, darker than the base hues,
so a white glyph holds 4.6:1. The brighter base hues gave 2.5–3.4:1. `[review]`

**The dark palette, in full.** Nothing outside this list exists; reuse a value
before proposing a new one. `[lint: token-values, hardcoded-color]`

- **Greys, one per role** (8 solids + 1 mix): `canvas` `#0d1117` page;
  `canvas-subtle` `#010409` the true-black inset, for off-card wells only and
  never a field, chip or button inside a card; `card` `#161b22` every elevated
  surface; `border-muted` `#21262d` the divider and the **control fill**
  (text input, select, textarea, composer, surface button, disabled button); `border`
  `#30363d` the card hairline; `control-border` `#6e7681` a field's boundary
  and the switch off-track; `fg-muted` `#7d8590` secondary text, placeholder
  and disabled text; `fg` `#e6edf3` primary text. `neutral-soft` is the one
  mix (`fg-muted` at 16%), the chip and filter-pill fill. `[review]`
- **Blues, one per role** (3 solids): `accent` `#2f81f7` links, focus ring and
  icons; `accent-fill` `#1f6feb` the solid primary fill (also `tile-blue`);
  `accent-text` `#58a6ff` text on an accent tint. `accent-soft`,
  `accent-border-soft` and `accent-border-strong` are mixes of `accent`. `[review]`

Measured on the control fill `#21262d` (fleet-config#1368): `fg` 12.88:1 (clears
4.5); `control-border` 3.31:1 (clears WCAG 1.4.11's 3:1); `fg-muted` 4.08:1,
which is **below 4.5:1**. That falls short for the placeholder. Disabled text is
exempt under WCAG 1.4.3 (inactive component), so the disabled recipe makes no AA
claim. The `border` hairline on the fill is 1.25:1 and decorative. The
fill itself is 1.14:1 against `card`; a field's boundary is `control-border`,
not the fill. The labelled `button-surface` shares this fill (fleet-config#1375);
its label is `fg` (12.88:1), not `fg-muted`, since a real label cannot take the
placeholder's 4.08:1 shortfall. `border` against the fill is the same 1.25:1.
The unselected choice of a range-tab row (the vendored `range-tab`) is the same
kind of labelled surface on a card and takes the same fill and `fg` label, never
`canvas-subtle`. `[review]`

The user-selectable theme-switching contract (pre-paint boot script, persisted
sun/moon toggle, dual `theme-color` metas) is defined in the
[Light theme](design.md) and applies unchanged; this theme's `canvas`
(`#0d1117`) is the dark `theme-color` meta value. `[lint: theme-toggle, color-scheme-theme]` So does the text-size
contract (Layout, "Text size"): `[review]` the same `<app>.textsize` key and
`html[data-textsize]` stamp, stamped by the same boot script, whichever theme
is showing. `[lint: text-size]`

## Typography

Unchanged from the Light theme: `[review]` the same system font stack, the same
Apple text styles and four-size cap, and the same case rule (no label in
capitals, `overline` included). `[lint: font-stack, font-scale, type-style, uppercase-role, overline-caps]`

## Layout

Unchanged from the Light theme. Reserve bottom padding equal to the nav height +
safe-area inset so the fixed bar never covers content. The wide layout
(`layout.wide`, 1100px and fine pointer: left rail + master-detail, width
by the shape of the view) applies unchanged. The rail is a `card` surface, so in dark it
sits one step above the canvas like any other card. `[review]`

## Elevation & Depth

This is where dark differs most: depth comes from **surface lightness**, not
shadow. `card` reads as elevated because it is lighter than `canvas`, reinforced
by the `border` hairline. Shadows are nearly invisible on a black canvas, so the
floating bottom-nav bar leans on its backdrop blur + a faint border rather than
its drop shadow to separate from content. The floating layers, the three tokens
and the rule that no shadow is pure black are those of
[`design.md`](design.md); the dark values are `--shadow`
`0 8px 24px rgba(1,4,9,0.6)`, `--tabbar-shadow` `0 10px 30px -6px
rgba(1,4,9,0.6)` and `--segment-shadow` `0 1px 3px rgba(1,4,9,0.6)`. `[review]`

## Shapes

Unchanged from the Light theme: `rounded.lg` cards, `rounded.md` buttons/inputs,
`rounded.pill` chips and active tab, `rounded.nav` nav bar, squircle icon tiles,
`rounded.group` settings groups, `rounded.code` inline code. `[review]`

## Motion

Unchanged from the Light theme: motion is functional, not decorative, and
`@media (prefers-reduced-motion: reduce)` collapses every authored transition and
animation to near-instant (`0.01ms`) while leaving functional timing delays
alone. See `design.md` for the full note. `[review]`

## Navigation & interaction (fleet contract — the part that must feel identical)

Identical to the [Light theme contract](design.md): fixed floating bottom-tab pill
on coarse pointers, a clear-glass bar anchored to the viewport (placed from the
top with `100lvh` in the installed app, whose page head sets the `black-translucent`
status-bar style), one active tab at a time (`accent-text` over the pill's
capsule, `aria-selected` tracked),
unselected tabs with no boundary (the 1.4.11 exemption: icon + label identify
them, pill and rail alike), `localStorage`-persisted selection, hidden under an open modal
(`body:has(dialog[open])`), tap targets ≥ 44px with icon + label, at most five
tabs with Settings never a tab but the page-header gear beside the theme toggle on every tab, every pane opening with the one
`page-header`, the same
tokenized `:focus-visible` ring on every interactive element, and the same
behavior rendered inline at the top on fine pointers, or as the left rail
at `layout.wide` (1100px) and up. The dark theme changes the
*colors* of these elements (the focus ring uses the brighter dark `accent`; the
bar tokens are `--tabbar-bg` `rgba(42,45,52,0.55)`, `--tabbar-border`
`rgba(255,255,255,0.14)`, `--tabbar-pill` `rgba(255,255,255,0.14)` and
`--tabbar-shadow` `0 10px 30px -6px rgba(1,4,9,0.6)`), never their *behavior*. `[review]`

## Components

Structurally unchanged from the Light theme — the four button tiers
(`button-primary` / `button-tint` / `button-ghost` / `button-surface`, one
shared `button-disabled` recipe; the accent derivatives are the same
`color-mix` strings over the brighter dark accent; the busy state is the same
flat disabled fill with its label in `ink` (12.88:1) rather than `muted`
(4.08:1), because a busy control still has to be read), `card`,
`control`, `switch`, `nav-bar`, `nav-tab`, `disclosure`, plus the `modal`,
`page-header`, `list-row`, `action-row`, glance card, `avatar`, status chip, `meter`, settings group, `segmented`, `history-mark`, `row-swipe`, `empty-state`, `icon-tile`, `icon-button`, `reference-pill`, `code-inline` / `file-chip`, `code-listing`, `chat-turn`, `toast` and `row-menu` **Component contracts** and the `icons.size` steps
defined in `design.md` — all with the vendored snippets from
`project-scaffolding` reused verbatim. The `scrollbar` thumb mixes the dark
`fg-muted`, so the same percentages hold in both themes. `[review]` Only values change for dark: the `switch` `[review]`
on-track is the **accent (`accent-fill`)**, at the dark `accent-fill` value
(never green); `[lint: switch-on-accent]` the `toast` is the same neutral frosted glass over the dark
nav-bar fill, `[review]` and only a real error tints; `[lint: toast-neutral]` the `avatar` badge is the dark
`success` / `danger` ringed in the dark `card`, and the status chip tones,
the page-header's exceptions line and the `meter` fill take the dark
`*-text` and base hues, with the same pace rule (and the same headroom
levels for an allocation bar); the header keeps its two actions and never a
third, a standing footnote sits behind the ⓘ info sheet, raw
identifiers stay off the faces, and every visible row verb is a plain
unpainted `icon-button` (no fill, border or shadow at rest, the glyph colour
the only state), all unchanged in dark; the `history-mark` strip keeps its healthy mark in the
dark `fg-muted` and colours only the exception in the dark base hues, its
unknown mark a dash; the `row-menu` surface is the one value that changes, `border-muted` (a step
above the dark `card`; light uses `canvas-subtle`), its header line is `fg`
(`headerColor`, 12.88:1 on `#21262d`; `fg-muted` would be 4.08:1), while its 44px rows, glyph,
placement band, stacking and danger-last rule are structural and unchanged, as
are the multi-column variant and the desktop (Qt) mapping; the shortcut hint is
`fg` (`hintColor`; `fg-muted` would be 4.08:1);
the `segmented` selected fill is the other value that changes: 30% `fg-muted`
over `card` (`#353b43`), a step above the `neutral-soft` track (`#262c34`),
because `card` itself is darker than the track and would read pressed in, not
raised (`fg` on it 9.6:1); `--segment-shadow` and `aria-pressed` are unchanged;
the `row-swipe` thresholds, the question row, the
launch pad's recency order, the labelled segmented sort, the unpainted
icon-only verb, the nav badge's every-tab feed, the build line of a pane
with no count and the plain-value health check are behavioural and
unchanged in dark; Modes are not alarms holds
unchanged in dark: a normal armed or heating state is the raised selected
segment, never a `danger` tint;
the black-hole rule holds for code in dark: the code chip sits on
`neutral-soft` and every listing and diff on `card` with a hairline, never
`canvas-subtle`, which is true black inside a dark card;
the `modal` disabled recipe is `fg-muted` on `border-muted` (4.08:1; disabled text is exempt from 1.4.3, measured above); the
`icon-tile` fills use the brighter dark `tile-*` values. The **Base UI — model
components on shadcn** rule in `design.md` applies here unchanged: every
interactive component is modelled on its shadcn component (structure + ARIA), then
skinned with the (dark) tokens. The **Async data & feedback**, **Touch
targets**, and **Charts** contracts and the **dense collection** composition
in `design.md` are behavioral and **theme-invariant** — they apply here
unchanged (`hit-target.min` is the same 44px in both themes); only the colours
they reference resolve to the dark values. `[review]`

## Do's and Don'ts

- **Do** keep behavior byte-for-byte identical to the Light theme — only values change. `[review]`
- **Do** lean on surface lightness, not shadow, for elevation on the dark canvas. `[review]`
- **Do** reserve bottom padding for the fixed nav so content is never occluded. `[review]`
- **Do** use the authored disabled recipe for disabled controls, never the browser default (which drops sub-AA); its measured ratio is above, and disabled text is exempt from 1.4.3. `[review]`
- **Don't** fill a field, chip, surface button or disabled button with `canvas-subtle` inside a card, or invent a grey: the palette above is closed. `[lint: dark-fill-token, dark-fill-selector, hardcoded-color]`
- **Don't** introduce a second accent or per-app navigation variants. `[review]`
- **Don't** use status colors decoratively — they signal state only. `[review]`
- **Don't** apply this spec to Streamlit POC spikes. `[review]`
