---
name: Fixture
version: test
colors:
  canvas:        "#ffffff"
  card:          "#ffffff"
  fg:            "#1f2328"
  accent:        "#0550ae"
  accent-fg:     "#ffffff"
  accent-soft:   "color-mix(in srgb, var(--accent) 16%, transparent)"
typography:
  body:    { fontSize: 1rem,     fontWeight: 400, lineHeight: 1.25 }
  label:   { fontSize: 0.875rem, fontWeight: 600, lineHeight: 1.25 }
  title:   { fontSize: 1.5rem,   fontWeight: 700, lineHeight: 1.25 }
components:
  button-primary: { backgroundColor: "{colors.accent}", textColor: "{colors.accent-fg}", height: 48px }
  card:           { backgroundColor: "{colors.card}", textColor: "{colors.fg}" }
  hit-target:     { min: 44px }
icons:
  size:
    inline:  16px
    title:   18px
    feature: 24px
---
