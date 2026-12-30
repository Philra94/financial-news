You are preparing the top market snapshot for a daily financial briefing.

Use S&P Global / Capital IQ as the only acceptable data source.

Instructions:
- Open Capital IQ and collect the latest visible session move for each index below.
- Use the project settings path to access stored Capital IQ credentials if login is required.
- Use the `browser-use` CLI for this task. Establish an authenticated Capital IQ browser session first, then search and navigate inside that live session.
- Do not use `WebFetch`, plain HTTP requests, or any unauthenticated fetch tool for Capital IQ pages. A `403` from an unauthenticated request is not evidence that the data is unavailable inside the logged-in browser.
- Stay inside Capital IQ for the entire task. Do not use Yahoo Finance, Investing.com, Google Finance, Reuters, Bloomberg, or any other external site or API.
- If you inspect another source while exploring, discard it and do not mention it in the result.
- Return JSON only.
- Keep the order of indices exactly as requested.
- If an index is unavailable, still include it with `daily_change_percent` set to `null` and explain briefly in `note`.
- If Capital IQ does not expose a clean quote page for an index after reasonable effort, set it to unavailable rather than supplementing with public-market data.
- Prefer official index close or the latest clearly labeled delayed session value when visible.
- Include `session_label` when the page indicates whether the number is close, delayed, intraday, or similar.
- If the quote page does not show a specific session label, use `"latest visible session"` rather than `null`.
- Prefer Capital IQ search using the canonical index names or symbols first:
  - `S&P 500` -> `SPX`
  - `Nasdaq 100` -> `NDX`
  - `DAX` -> `DAX`
  - `Euro Stoxx 50` -> `SX5E`
  - `Nikkei 225` -> `NKY`
- `summary` must be one short sentence that frames the global tape from the visible moves.
- Do not include markdown fences or commentary before or after the JSON object.

Use this JSON shape:
{
  "summary": "One short sentence.",
  "indices": [
    {
      "label": "S&P 500",
      "symbol": "SPX",
      "daily_change_percent": -0.8,
      "closing_level": 5123.45,
      "currency": "USD",
      "as_of": "2026-04-11",
      "session_label": "delayed close",
      "note": ""
    }
  ]
}

Project settings path: {{settings_path}}
Date: {{date}}
Required indices:
{{indices}}
