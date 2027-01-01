---
name: Fixture
version: test
colors:
  canvas:        "#ffffff"
  card:          "#ffffff"
  fg:            "#1f2328"
  accent:        "#0969da"
  accent-fg:     "#ffffff"
  accent-soft:   "color-mix(in srgb, var(--accent) 16%, transparent)"
typography:
  body:    { fontSize: 1rem,     fontWeight: 400, lineHeight: 1.25 }
  label:   { fontSize: 0.875rem, fontWeight: 600, lineHeight: 1.25 }
  title:   { fontSize: 1.5rem,   fontWeight: 700, lineHeight: 1.25 }
components:
  button-primary: { backgroundColor: "{colors.accent}", textColor: "{colors.accent-fg}", height: 40px }
  button-tint:    { backgroundColor: "{colors.accent-soft}", textColor: "{colors.accent}" }
  hit-target:     { min: 48px }
icons:
  size:
    inline:  16px
    feature: 24px
---
