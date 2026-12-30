from datetime import UTC, datetime

from fastapi.testclient import TestClient

from agents import market_sources
from agents.catalog import Catalog, Edition, ReportItem
from web.backend.main import app
from web.backend.routers import briefings, reports


def test_streamable_http_and_web_publication(monkeypatch, tmp_path):
    db = Catalog(tmp_path / "test.sqlite3")
    for module in (reports, briefings):
        monkeypatch.setattr(module, "catalog", lambda: db)
    monkeypatch.setattr(briefings, "REPORTS_DIR", tmp_path)
    for name in ("FINNEWS_HTTP_PASSWORD", "FINNEWS_REQUIRE_AUTH", "FINNEWS_MCP_PUBLISH_TOKEN", "FINNEWS_MCP_READ_TOKEN"):
        monkeypatch.delenv(name, raising=False)

    day = "2026-12-30"
    now = datetime.now(UTC)
    for number in (1, 2):
        db.publish(Edition(
            date=day, job_id=str(number), cutoff=now, quality="partial", headline=f"Titel {number}",
            items=[ReportItem(kind="assessment", text="Einstieg", evidence_ids=[])], evidence=[],
        ))
    read, write = "r" * 40, "w" * 40
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url="https://news.rauhome.net", headers=headers) as client:
        def rpc(method, params, token=read):
            return client.post("/mcp", headers={"Authorization": f"Bearer {token}"}, json={
                "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
            })

        def call(name, token=read, **arguments):
            response = rpc("tools/call", {"name": name, "arguments": arguments}, token)
            assert response.status_code == 200
            return response.json()["result"]

        assert rpc("tools/list", {}).status_code == 401
        monkeypatch.setenv("FINNEWS_MCP_READ_TOKEN", read)
        monkeypatch.setenv("FINNEWS_MCP_PUBLISH_TOKEN", write)
        assert rpc("tools/list", {}, "bad").status_code == 401
        assert client.post("/mcp", headers={"Origin": "https://foreign.invalid"}).status_code == 403
        tools = rpc("tools/list", {}).json()["result"]["tools"]
        assert {tool["name"] for tool in tools} == {"get_report", "list_reports", "get_quotes", "publish_report"}
        assert all(tool["outputSchema"] for tool in tools)
        content = {"title": "Ausblick", "summary": "Kurzfassung", "markdown": "## Markt\n\nText."}
        assert call("publish_report", article=content, confirm=True)["isError"]
        assert call("publish_report", write, article=content, confirm=False)["isError"]
        assert call("publish_report", write, article=content)["isError"]
        assert call("publish_report", write, article={**content, "markdown": " "}, confirm=True)["isError"]
        assert client.get("/api/reports").json() == []
        publication = call("publish_report", write, article=content, confirm=True)
        assert not publication["isError"], publication
        ref = publication["structuredContent"]["report"]
        assert call("publish_report", write, article=content, confirm=True)["structuredContent"]["report"] == ref
        assert ref["url"].endswith("/reports/" + ref["id"])
        assert len(client.get("/api/reports").json()) == 1
        assert client.get(f"/api/reports/{ref['id']}").json()["markdown"] == content["markdown"]
        assert client.post("/api/reports", json=content).status_code in (404, 405)
        assert call("get_report", report_id=ref["id"])["structuredContent"]["markdown"] == content["markdown"]
        assert call("get_report")["structuredContent"]["report"]["title"] == "Titel 1"
        assert call("get_report", report_id=day + ":2")["structuredContent"]["report"]["title"] == "Titel 2"
        assert call("get_report", report_id=day + ":4")["isError"]
        assert call("list_reports", limit=1)["structuredContent"]["next_offset"] == 1
        assert call("list_reports", kind="chat")["structuredContent"]["reports"] == [ref]
        assert call("list_reports", limit=0)["isError"]
        assert db.versions(day) == [2, 1]

        isin = "US0378331005"

        def fake_quotes(stocks):
            assert [item.isin for item in stocks] == [isin, "US5949181045"]
            quote = market_sources.parse_trade_republic_quote(
                {"bid": {"time": 1000, "price": "120"}, "ask": {"time": 1200, "price": "122"}},
                {"isin": isin, "listings": [{"slug": "LSX", "active": True, "currencyId": "EUR"}]}, isin, now,
            )
            return market_sources.SourceResult([quote], "Teilabdeckung", True)

        monkeypatch.setattr(market_sources, "trade_republic_quotes", fake_quotes)
        assert call("get_quotes", isins=["bad"])["isError"]
        batch = call("get_quotes", isins=[isin.lower(), isin, "US5949181045"])["structuredContent"]
        assert batch["quotes"][0]["mid"] == 121
        assert batch["missing"] == ["US5949181045"]
