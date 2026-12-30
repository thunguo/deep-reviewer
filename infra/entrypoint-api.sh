#!/usr/bin/env sh
set -eu

DATA_DIR="${INSTANCE_DATA_DIR:-/app/.data}"
SECRETS_FILE="${DATA_DIR}/.instance_secrets"
mkdir -p "${DATA_DIR}"

# Preserve any explicitly supplied host environment secrets so partial overrides
# (e.g., setting only APP_SECRET_KEY) are never clobbered when loading `.instance_secrets`.
USER_APP_SECRET_KEY="${APP_SECRET_KEY:-}"
USER_TOKEN_ENCRYPTION_KEY="${TOKEN_ENCRYPTION_KEY:-}"

# Auto-generate and persist APP_SECRET_KEY + TOKEN_ENCRYPTION_KEY in shared volume when unset
# so zero-.env Quickstart restarts keep identical encryption keys across api & worker containers.
if [ -z "${USER_APP_SECRET_KEY}" ] || [ -z "${USER_TOKEN_ENCRYPTION_KEY}" ]; then
  if [ -f "${SECRETS_FILE}" ]; then
    chmod 0600 "${SECRETS_FILE}" 2>/dev/null || true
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
      chmod 0600 "${SECRETS_FILE}" 2>/dev/null || true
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
      chmod 0600 "${SECRETS_FILE}.tmp"
      mv "${SECRETS_FILE}.tmp" "${SECRETS_FILE}"
      # shellcheck disable=SC1090
      . "${SECRETS_FILE}"
    fi
  fi

  if [ -n "${USER_APP_SECRET_KEY}" ]; then
    APP_SECRET_KEY="${USER_APP_SECRET_KEY}"
  fi
  if [ -n "${USER_TOKEN_ENCRYPTION_KEY}" ]; then
    TOKEN_ENCRYPTION_KEY="${USER_TOKEN_ENCRYPTION_KEY}"
  fi
  export APP_SECRET_KEY
  export TOKEN_ENCRYPTION_KEY
fi

if [ "${RUN_DB_MIGRATIONS:-false}" = "true" ]; then
  echo "[entrypoint] Running safe Alembic migrations..."
  uv run --no-sync deepreviewer db-migrate
fi

exec "$@"
