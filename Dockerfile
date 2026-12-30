FROM node:22-bookworm-slim AS frontend-build
WORKDIR /app/web/frontend

COPY web/frontend/package.json web/frontend/package-lock.json ./
RUN npm ci
COPY web/frontend ./
RUN npm run build

FROM node:22-bookworm-slim AS codex-build
ARG CODEX_VERSION=0.170.0
RUN npm install --prefix /opt/codex --no-audit --no-fund "@openai/codex@${CODEX_VERSION}"

FROM python:3.11-slim-bookworm AS runtime
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/app \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

COPY requirements.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates ffmpeg libatomic1 poppler-utils tesseract-ocr tzdata \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r requirements.txt
RUN python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 1000 app \
    && useradd --uid 1000 --gid 1000 --create-home --home-dir /home/app app \
    && mkdir -p /app/config /app/data \
    && chown -R app:app /app/config /app/data /ms-playwright

COPY --from=codex-build /usr/local/bin/node /usr/local/bin/node
COPY --from=codex-build /opt/codex/ /opt/codex/
RUN ln -s /opt/codex/node_modules/.bin/codex /usr/local/bin/codex

COPY --chown=app:app agents ./agents
COPY --chown=app:app cli ./cli
COPY --chown=app:app .agents ./.agents
COPY --chown=app:app web/__init__.py ./web/__init__.py
COPY --chown=app:app web/backend ./web/backend
COPY --from=frontend-build /app/web/frontend/dist ./web/frontend/dist

USER app
RUN codex --version
EXPOSE 8080
CMD ["uvicorn", "web.backend.main:app", "--host", "0.0.0.0", "--port", "8080"]
