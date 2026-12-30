#!/usr/bin/env sh
set -eu

DATA_DIR="${INSTANCE_DATA_DIR:-/app/.data}"
SECRETS_FILE="${DATA_DIR}/.instance_secrets"
mkdir -p "${DATA_DIR}"

# Auto-generate and persist APP_SECRET_KEY + TOKEN_ENCRYPTION_KEY in shared volume when unset
# so zero-.env Quickstart restarts keep identical encryption keys across api & worker containers.
if [ -z "${APP_SECRET_KEY:-}" ] || [ -z "${TOKEN_ENCRYPTION_KEY:-}" ]; then
  if [ -f "${SECRETS_FILE}" ]; then
    # shellcheck disable=SC1090
    . "${SECRETS_FILE}"
  else
    # Wait briefly if worker starts right alongside api
    if [ "${RUN_DB_MIGRATIONS:-false}" != "true" ]; then
      i=0
      while [ ! -f "${SECRETS_FILE}" ] && [ "$i" -lt 15 ]; do
        sleep 1
        i=$((i + 1))
      done
    fi
    if [ -f "${SECRETS_FILE}" ]; then
      # shellcheck disable=SC1090
      . "${SECRETS_FILE}"
    else
      GEN_APP_SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
      GEN_ENC_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
      umask 077
      {
        echo "APP_SECRET_KEY=${GEN_APP_SECRET}"
        echo "TOKEN_ENCRYPTION_KEY=${GEN_ENC_KEY}"
      } > "${SECRETS_FILE}.tmp"
      mv "${SECRETS_FILE}.tmp" "${SECRETS_FILE}"
      # shellcheck disable=SC1090
      . "${SECRETS_FILE}"
    fi
  fi
  export APP_SECRET_KEY
  export TOKEN_ENCRYPTION_KEY
fi

if [ "${RUN_DB_MIGRATIONS:-false}" = "true" ]; then
  echo "[entrypoint] Running safe Alembic migrations..."
  uv run --no-sync python scripts/safe_migrate.py
fi

exec "$@"
