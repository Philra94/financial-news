from agents.utils import extract_tickers, unwrap_markdown_response


def test_unwrap_markdown_response_strips_outer_markdown_fence() -> None:
    response = """```markdown
# Morning Briefing

Briefing body
```"""

    assert unwrap_markdown_response(response) == "# Morning Briefing\n\nBriefing body"


def test_unwrap_markdown_response_keeps_plain_markdown() -> None:
    response = "# Morning Briefing\n\nBriefing body"

    assert unwrap_markdown_response(response) == response


def test_extract_tickers_ignores_common_non_ticker_words() -> None:
    text = "WHO will lose less than the broader market while NVDA and MSFT stay in focus."

    assert extract_tickers(text) == ["NVDA", "MSFT"]
