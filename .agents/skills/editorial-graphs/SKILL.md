---
name: editorial-graphs
description: Create and refine data charts for Financial News briefings, special editions, and claim research using the site's light and dark themes. Use for chart design, SVG assets, chart-spec blocks, and their placement in articles.
---

# Editorial Graphs

Use a chart when readers need to see a trend, an inflection, or a comparison across a few values. A short table serves precise lookups. Give each chart a single finding, name the measured instrument and unit, and show the period and baseline used to calculate changes.

## Match Financial News

Treat the chart as a figure within the article. Use the app's `--panel` for the chart background and `--paper` for the surrounding page. Follow the existing Markdown figure's spacing and use one fine border or a horizontal rule. Avoid a white plot rectangle against a dark panel, doubled frames, shadows, or decorative gradients.

Read the current tokens and typography in [index.css](../../../web/frontend/src/index.css). For generated SVGs use [chart_style.py](../../../agents/chart_style.py), which carries the same color roles inside the SVG. An image loaded through Markdown has its own styling context. Give it light defaults and a `prefers-color-scheme: dark` override.

| Role | App token | Light | Dark |
| --- | --- | --- | --- |
| Figure surface | `--panel` | `#faf9f6` | `#2a2f37` |
| Titles, labels, and neutral series | `--ink` | `#0b0d10` | `#f3f2ee` |
| Ticks, units, and sources | `--pencil` | `#5b626c` | `#c8cbd0` |
| Rules and guides | `--fog` | `#c8cbd0` | `#5b626c` |
| Highlighted series or event | `--blue` | `#1c6296` | `#aacce9` |
| Event or comparison background | `--blue-wash` | `#e1edf8` | `#124b75` |
| Additional series where needed | `--cyan` | `#17615f` | `#a2d2cf` |

Use **Geist** for titles and labels, and **Martian Mono** or tabular numerals for values and times. Use a short, sentence-case title. Keep the comparators in neutral ink or a distinct line pattern. Blue emphasizes the series or event the article discusses. Encode gain and loss with signed values and position relative to the baseline. Distinguish overlapping lines with a dash, marker shape, or direct label as well as color.

Use the pale blue surface to locate a documented period or anchor an event label. Mark a single timestamp with a rule. Match the width and precision of the marker to the time resolution of the data. Keep guides quieter than the data and label any rebasing, trading venue, currency, or timezone that affects interpretation.

## Lay out for the article

- Choose a line for a time series and horizontal bars for a ranking. Start comparison bars at zero. Keep labels close to their marks and reserve space for the longest label and its value.
- Use a few ticks and place the source within the figure or immediately beneath it. Give the image concise alt text that includes the finding. Keep key values in the surrounding prose or an accompanying table.
- Check the figure at the actual article width in light and dark mode, including a phone. For dense figures, use a compact layout within the same SVG or simplify the chart. Reduce tick count and move labels before shrinking the type. Use same-origin or embedded assets so the figure renders in the Markdown image and when opened directly.
- If a supported `chart-spec` can describe the comparison, use the existing pipeline instead of handcrafting a separate SVG. For an editorial figure, save the SVG in a served report directory and link it with regular Markdown image syntax. Use `/report-assets/{day}/assets/charts/...` for briefing and claim charts or the report's existing asset path for a special edition.

See [examples.md](examples.md) for an embedded figure, a ranked comparison, and an event chart.
