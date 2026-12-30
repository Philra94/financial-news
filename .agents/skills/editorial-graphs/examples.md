# Financial News chart examples

## A monthly trend

```md
![Der Halbleiter-ETF fiel bis zum 20. November stärker als die drei Vergleichs-ETFs.](/report-assets/2026-11-21/sonderausgabe/grafiken/01-etf-verlauf.svg)
```

Place the blue semiconductor line over light horizontal guides on `--panel`. Use a labeled baseline of 100, share the same start date across the four ETFs, and put a value beside each line label. Give neutral lines distinct stroke patterns. In a compact view, use fewer ticks and shorter labels, with the instrument names spelled out in the article.

## A ranked comparison

```md
![Am Freitag fielen alle sieben Aktien der an der Anthropic-Privatplatzierung beteiligten Gruppen. Nvidia verlor auf LSX 11,65 %.](/report-assets/2026-11-21/sonderausgabe/grafiken/02-privatplatzierung.svg)
```

Align the names, bars, and signed values in columns. Use dark neutral bars and highlight Nvidia in blue because the report discusses it. Align all bars to the zero rule. Keep the dates, EUR basis, and Trade Republic / LS Exchange source visible.

## An event in a price series

Use a blue rule and a small tinted label for the first print or the release time. Provide the timestamp and timezone. Keep previously observed prices visible on the same axis so readers can check the sequence. A shaded period represents a known interval and should be named. Keep facts about timing and claims about causes distinct.

For a standard generated figure, prefer a supported `chart-spec` block as described in [research_sp_data.md](../../../agents/prompts/research_sp_data.md). The renderer writes the SVG and replaces the block with a served image link.
