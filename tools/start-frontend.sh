#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export EMBODI_FRONTEND_ROOT="${EMBODI_FRONTEND_ROOT:-$project_root/dist}"
export EMBODI_BACKEND_UPSTREAM="${EMBODI_BACKEND_UPSTREAM:-127.0.0.1:8000}"
export EMBODI_FRONTEND_PORT="${EMBODI_FRONTEND_PORT:-8080}"
caddy_bin="${CADDY_BIN:-$project_root/.runtime/bin/caddy}"

if [[ ! -x "$caddy_bin" ]]; then
    printf 'Caddy is missing: %s. Install the official binary or set CADDY_BIN.\n' "$caddy_bin" >&2
    exit 1
fi
if [[ ! -f "$EMBODI_FRONTEND_ROOT/index.html" ]]; then
    printf 'Frontend build is missing: %s/index.html. Run npm run build first.\n' "$EMBODI_FRONTEND_ROOT" >&2
    exit 1
fi

exec "$caddy_bin" run --config "$project_root/tools/frontend.Caddyfile" --adapter caddyfile
