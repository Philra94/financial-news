#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

compose=(docker compose)
if [[ -z "${COMPOSE_FILE:-}" && -f compose.release.local.yml ]]; then
    compose+=(-f docker-compose.yml)
    if [[ -f compose.traefik.yml ]]; then
        compose+=(-f compose.traefik.yml)
    fi
    compose+=(-f compose.release.local.yml)
fi

"${compose[@]}" up -d --no-build --no-recreate --wait web worker
"${compose[@]}" up -d --no-build --no-recreate filings || logger -t financial-news-daily "Filings-Dienst konnte nicht gestartet werden."
"${compose[@]}" exec -T worker python -m cli.main run-scheduled
