from __future__ import annotations

import base64
import binascii
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from starlette.routing import Route

from agents.catalog import catalog
from agents.paths import FRONTEND_DIST_DIR, REPORTS_DIR, ensure_directories, report_charts_dir
from web.backend import news_mcp
from web.backend.routers import briefings, filings, reports, research, settings, sources, status, videos

ensure_directories()


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with news_mcp.server.session_manager.run():
        yield


app = FastAPI(title="Financial News", lifespan=lifespan)
# Dispatch the exact SDK path without a trailing-slash redirect on JSON-RPC POSTs.
app.router.routes.append(Route("/mcp", endpoint=news_mcp.http_app))


@app.middleware("http")
async def protect_app(request: Request, call_next: Callable) -> Response:
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower():
            return JSONResponse({"detail": "Anfragen müssen von dieser Anwendung kommen."}, status_code=403)
    if request.url.path not in ("/healthz", "/mcp"):
        password = os.getenv("FINNEWS_HTTP_PASSWORD")
        if password or os.getenv("FINNEWS_REQUIRE_AUTH") == "1":
            if not password:
                return JSONResponse({"detail": "App-Zugang wurde noch nicht eingerichtet."}, status_code=503)
            user = os.getenv("FINNEWS_HTTP_USER", "financial-news")
            scheme, _, encoded = request.headers.get("authorization", "").partition(" ")
            try:
                supplied = base64.b64decode(encoded, validate=True) if scheme.lower() == "basic" else b""
            except (ValueError, binascii.Error):
                supplied = b""
            if not secrets.compare_digest(supplied, f"{user}:{password}".encode()):
                return JSONResponse(
                    {"detail": "Anmeldung erforderlich."}, status_code=401,
                    headers={"WWW-Authenticate": 'Basic realm="Financial News", charset="UTF-8"'},
                )
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/api/") or request.url.path == "/mcp":
        response.headers["Cache-Control"] = "no-store"
    return response


app.include_router(briefings.router)
app.include_router(filings.router)
app.include_router(reports.router)
app.include_router(research.router)
app.include_router(settings.router)
app.include_router(sources.router)
app.include_router(status.router)
app.include_router(videos.router)

assets_dir = FRONTEND_DIST_DIR / "assets"
if assets_dir.exists():
    app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
licenses_dir = FRONTEND_DIST_DIR / "licenses"
if licenses_dir.is_dir():
    app.mount("/licenses", StaticFiles(directory=licenses_dir), name="licenses")


@app.get("/healthz")
def healthcheck() -> dict[str, bool]:
    catalog()
    return {"ok": True}


@app.get("/report-assets/{day}/assets/charts/{filename}")
def chart_asset(day: date, filename: str) -> FileResponse:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,170}\.(?:svg|png|webp|jpg|jpeg)", filename):
        raise HTTPException(404, "Diagramm fehlt.")
    directory = report_charts_dir(day.isoformat()).resolve()
    path = (directory / filename).resolve()
    if path.parent != directory or not path.is_relative_to(REPORTS_DIR.resolve()) or not path.is_file():
        raise HTTPException(404, "Diagramm fehlt.")
    return FileResponse(path, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})


@app.get("/report-assets/{day}/sonderausgabe/{filename:path}")
def special_report_asset(day: date, filename: str) -> FileResponse:
    reports = REPORTS_DIR.resolve()
    directory = reports / day.isoformat() / "sonderausgabe"
    path = (directory / filename).resolve()
    if (
        not path.is_relative_to(directory)
        or path.suffix not in {".html", ".md", ".svg", ".csv", ".json", ".txt", ".xml"}
        or not path.is_file()
    ):
        raise HTTPException(404, "Datei der Sonderausgabe fehlt.")
    return FileResponse(path, headers={
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    })


@app.get("/{full_path:path}")
def spa(full_path: str) -> FileResponse:
    if full_path.startswith(("api/", "report-assets/")):
        raise HTTPException(404, "Pfad fehlt.")
    index_path = Path(FRONTEND_DIST_DIR / "index.html")
    if not index_path.exists():
        raise HTTPException(503, "Das Frontend wurde noch nicht gebaut.")
    return FileResponse(index_path)
