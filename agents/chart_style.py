"""Self-contained SVG colors matching the Financial News frontend tokens."""

# Keep the light and dark values in sync with web/frontend/src/index.css.
PANEL = "var(--chart-panel, #faf9f6)"
INK = "var(--chart-ink, #0b0d10)"
MUTED = "var(--chart-muted, #5b626c)"
RULE = "var(--chart-rule, #c8cbd0)"
ACCENT = "var(--chart-accent, #1c6296)"
WASH = "var(--chart-wash, #e1edf8)"
CYAN = "var(--chart-cyan, #17615f)"

SVG_THEME = """\
:root {
  color-scheme: light dark;
  font-family: 'Geist', 'Helvetica Neue', Arial, sans-serif;
  --chart-panel: #faf9f6;
  --chart-ink: #0b0d10;
  --chart-muted: #5b626c;
  --chart-rule: #c8cbd0;
  --chart-accent: #1c6296;
  --chart-wash: #e1edf8;
  --chart-cyan: #17615f;
}
@media (prefers-color-scheme: dark) {
  :root {
    --chart-panel: #2a2f37;
    --chart-ink: #f3f2ee;
    --chart-muted: #c8cbd0;
    --chart-rule: #5b626c;
    --chart-accent: #aacce9;
    --chart-wash: #124b75;
    --chart-cyan: #a2d2cf;
  }
}
.chart-value {
  font-family: 'Martian Mono', ui-monospace, monospace;
  font-variant-numeric: tabular-nums;
}
"""
