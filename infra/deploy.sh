#!/usr/bin/env bash
# =============================================================================
# DeepReviewer Production Deployment & Update Script (Ubuntu / Debian)
#
# Usage:
#   ./infra/deploy.sh [--with-seata-sandbox] [--rebuild-sandbox] [--setup-caddy] [--skip-web-build]
#
# Prerequisites:
#   - `.env` configured in repository root (chmod 600 .env)
#   - Docker, uv, Node.js 20+, and Caddy installed (or run `./infra/bootstrap-ubuntu.sh` first)
# =============================================================================

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_USER="${APP_USER:-$(id -un)}"
USER_HOME="$(eval echo "~${APP_USER}")"
export PATH="${USER_HOME}/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:${PATH}"

WITH_SEATA_SANDBOX=false
REBUILD_SANDBOX=false
SETUP_CADDY=false
SKIP_WEB_BUILD=false

for arg in "$@"; do
  case "$arg" in
    --with-seata-sandbox) WITH_SEATA_SANDBOX=true ;;
    --rebuild-sandbox) WITH_SEATA_SANDBOX=true; REBUILD_SANDBOX=true ;;
    --setup-caddy) SETUP_CADDY=true ;;
    --skip-web-build) SKIP_WEB_BUILD=true ;;
    *) echo "Unknown option: $arg"; exit 1 ;;
  esac
done

cd "$APP_DIR"

if [[ ! -f ".env" ]]; then
  echo "ERROR: ${APP_DIR}/.env not found. Copy .env.example to .env and fill in production secrets first."
  exit 1
fi

chmod 600 .env
# Parse .env safely (handles unquoted spaces & globs like cron expressions `0 9 * * *`)
eval "$(python3 - <<'PY'
import shlex
from pathlib import Path

for raw in Path(".env").read_text(encoding="utf-8").splitlines():
    line = raw.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    k = k.strip()
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        v = v[1:-1]
    if k.isidentifier():
        print(f"export {k}={shlex.quote(v)}")
PY
)"

for req_bin in docker uv node npm; do
  if ! command -v "$req_bin" >/dev/null 2>&1; then
    echo "ERROR: Required command '${req_bin}' not found. Run ./infra/bootstrap-ubuntu.sh first."
    exit 1
  fi
done

DOCKER_CMD="docker"
if ! docker ps >/dev/null 2>&1; then
  DOCKER_CMD="sudo docker"
fi

echo "==> [1/6] Ensuring runtime data directories exist"
mkdir -p "${WORKSPACE_ROOT_DIR:-${APP_DIR}/.data/workspaces}" "${GIT_MIRROR_ROOT_DIR:-${APP_DIR}/.data/mirrors}"

echo "==> [2/6] Ensuring PostgreSQL 16 container (bound strictly to 127.0.0.1:5432)"
PG_PASS="$(python3 -c '
import os, urllib.parse
u = urllib.parse.urlparse(os.environ.get("DATABASE_URL", ""))
print(urllib.parse.unquote(u.password or ""))
')"
if [[ -z "$PG_PASS" ]]; then
  echo "ERROR: Could not extract password from DATABASE_URL in .env"
  exit 1
fi

if $DOCKER_CMD ps -a --format '{{.Names}}' | grep -qx 'deepreviewer-postgres'; then
  $DOCKER_CMD start deepreviewer-postgres >/dev/null
else
  $DOCKER_CMD volume create deepreviewer_pg_data >/dev/null
  $DOCKER_CMD run -d \
    --name deepreviewer-postgres \
    --restart unless-stopped \
    -p 127.0.0.1:5432:5432 \
    -e POSTGRES_USER=deepreviewer \
    -e POSTGRES_PASSWORD="${PG_PASS}" \
    -e POSTGRES_DB=deepreviewer \
    -v deepreviewer_pg_data:/var/lib/postgresql/data \
    postgres:16-alpine \
    postgres -c shared_buffers=128MB -c work_mem=4MB -c max_connections=100 >/dev/null
fi

echo -n "    Waiting for PostgreSQL..."
for _ in $(seq 1 30); do
  if $DOCKER_CMD exec deepreviewer-postgres pg_isready -U deepreviewer -d deepreviewer >/dev/null 2>&1; then
    echo " ready."
    break
  fi
  sleep 1
done

SANDBOX_IMAGE="deepreviewer/sandbox-seata-go:go1.20-go1.25"
echo "==> [3/6] Sandbox image check (adaptive language sandboxes are used by default)"
if [[ "$WITH_SEATA_SANDBOX" == "true" ]]; then
  if [[ -f "packs/seata-go/Dockerfile.sandbox" ]]; then
    if [[ "$REBUILD_SANDBOX" == "true" ]] || ! $DOCKER_CMD image inspect "${SANDBOX_IMAGE}" >/dev/null 2>&1; then
      echo "    Building optional Seata-Go sandbox image (${SANDBOX_IMAGE})..."
      $DOCKER_CMD build -t "${SANDBOX_IMAGE}" -f packs/seata-go/Dockerfile.sandbox packs/seata-go
    else
      echo "    Seata-Go sandbox image already present (pass --rebuild-sandbox to rebuild)."
    fi
  else
    echo "    Skipping optional Seata-Go sandbox build (packs/seata-go/Dockerfile.sandbox not found)."
  fi
else
  echo "    Skipping optional Seata-Go sandbox build (pass --with-seata-sandbox if needed)."
fi

echo "==> [4/6] Syncing Python 3.12 virtualenv & running safe Alembic migrations"
uv sync --python 3.12 --no-dev
.venv/bin/python scripts/safe_migrate.py

if [[ "$SKIP_WEB_BUILD" != "true" ]]; then
  echo "==> [5/6] Building domain-agnostic Next.js production bundle (runtime /api/* proxy)"
  (
    cd "${APP_DIR}/apps/web"
    npm ci
    NODE_OPTIONS="--max-old-space-size=1024 --dns-result-order=ipv4first" \
      npm run build
  )
else
  echo "==> [5/6] Skipping Next.js build (--skip-web-build)"
fi

echo "==> [6/6] Installing & restarting systemd services"
for svc in deepreviewer-api deepreviewer-worker deepreviewer-web; do
  sed \
    -e "s|__APP_DIR__|${APP_DIR}|g" \
    -e "s|__APP_USER__|${APP_USER}|g" \
    -e "s|__USER_HOME__|${USER_HOME}|g" \
    "${APP_DIR}/infra/systemd/${svc}.service" | sudo tee "/etc/systemd/system/${svc}.service" >/dev/null
done

sudo systemctl daemon-reload
sudo systemctl enable --now deepreviewer-api deepreviewer-worker deepreviewer-web
sudo systemctl restart deepreviewer-api deepreviewer-worker deepreviewer-web

if [[ "$SETUP_CADDY" == "true" ]]; then
  DOMAIN="$(python3 -c '
import os, urllib.parse
u = urllib.parse.urlparse(os.environ.get("WEB_BASE_URL", ""))
print(u.hostname or "")
')"
  if [[ -z "$DOMAIN" ]]; then
    echo "ERROR: Could not extract domain from WEB_BASE_URL in .env"
    exit 1
  fi
  echo "==> Configuring Caddy HTTPS reverse proxy for ${DOMAIN}"
  sudo mkdir -p /etc/caddy
  sed "s|review\.example\.com|${DOMAIN}|g" "${APP_DIR}/infra/Caddyfile.example" | sudo tee /etc/caddy/Caddyfile >/dev/null
  sudo caddy validate --config /etc/caddy/Caddyfile
  sudo systemctl enable --now caddy
  sudo systemctl reload caddy
fi

echo "==> Verifying local service health"
for _ in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
curl -fsS http://127.0.0.1:8000/api/health && echo ""
curl -fsSI http://127.0.0.1:3000 | head -n 2
echo "Deployment complete!"
