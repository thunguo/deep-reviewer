"""DeepReviewer v1.14.0 tests: production secret fail-fast guard, container/entrypoint/runbook contracts, and enriched notification delivery diagnostics."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import (
    DEFAULT_INSECURE_APP_SECRET,
    DEFAULT_INSECURE_ENC_KEY,
    Settings,
    validate_production_secrets,
)
from reviewer_core.persistence import (
    DatabaseManager,
    NotificationChannel,
    NotificationDelivery,
    User,
    UserRole,
)
from reviewer_core.persistence.safe_migrate import run_safe_migrate
from reviewer_core.security import create_session_token

from reviewer_core import __version__ as CORE_VERSION

REPO_ROOT = Path(__file__).resolve().parents[1]
PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_V114 = "deepreviewer_v114_test"
SA_V114 = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_V114}"


def _reset_db(name: str = DB_V114) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


def test_m1_production_secret_fail_fast_and_escape_hatch() -> None:
    assert tuple(int(p) for p in CORE_VERSION.split(".")) >= (1, 14, 0)

    # 1. Production with default secrets raises RuntimeError
    prod_default = Settings(
        app_env="production",
        app_secret_key=DEFAULT_INSECURE_APP_SECRET,
        token_encryption_key=DEFAULT_INSECURE_ENC_KEY,
    )
    assert prod_default.secrets_hardened is False
    with pytest.raises(RuntimeError, match="APP_ENV=production"):
        validate_production_secrets(prod_default)
    with pytest.raises(RuntimeError, match="APP_ENV=production"):
        create_app(settings=prod_default)

    # 2. Production with strong secrets passes cleanly
    prod_strong = Settings(
        app_env="production",
        app_secret_key="a-very-strong-random-production-secret-key-at-least-48-chars",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    assert prod_strong.secrets_hardened is True
    assert validate_production_secrets(prod_strong) == []

    # 3. Explicit escape hatch permits isolated testing even in production mode
    prod_override = Settings(
        app_env="production",
        app_secret_key=DEFAULT_INSECURE_APP_SECRET,
        token_encryption_key=DEFAULT_INSECURE_ENC_KEY,
        allow_insecure_dev_secrets=True,
    )
    assert len(validate_production_secrets(prod_override)) == 2

    # 4. Non-production reports issues without raising
    dev_cfg = Settings(
        app_env="development",
        app_secret_key=DEFAULT_INSECURE_APP_SECRET,
        token_encryption_key=DEFAULT_INSECURE_ENC_KEY,
    )
    assert len(validate_production_secrets(dev_cfg)) == 2


def test_m2_container_entrypoint_env_example_and_runbook_contracts(tmp_path: Path) -> None:
    # 1. Dockerfile.web runs non-root USER node
    web_df = (REPO_ROOT / "infra" / "Dockerfile.web").read_text(encoding="utf-8")
    assert "USER node" in web_df
    assert "--chown=node:node" in web_df

    # 2. Quickstart compose includes web healthcheck & secret passthrough
    qs = (REPO_ROOT / "docker-compose.quickstart.yml").read_text(encoding="utf-8")
    assert "APP_SECRET_KEY:" in qs
    assert "TOKEN_ENCRYPTION_KEY:" in qs
    assert "ALLOW_PRIVATE_WEBHOOK_TARGETS:" in qs
    assert "wget -qO- http://127.0.0.1:3000" in qs

    # 3. .env.example & runbook cover v1.14 production settings
    env_ex = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for key in (
        "GITLAB_OAUTH_CLIENT_ID",
        "OIDC_ISSUER_URL",
        "ALLOW_PRIVATE_WEBHOOK_TARGETS",
        "METRICS_BEARER_TOKEN",
        "FORGE_CA_BUNDLE",
    ):
        assert key in env_ex
    runbook = (REPO_ROOT / "docs" / "production-upgrade-runbook.md").read_text(encoding="utf-8")
    assert "v1.14.0" in runbook
    assert "secrets_hardened" in runbook
    assert "X-Forwarded-Host" in runbook

    # 4. Entrypoint shell syntax & partial override preservation (APP_SECRET_KEY not clobbered!)
    ep = REPO_ROOT / "infra" / "entrypoint-api.sh"
    assert subprocess.run(["sh", "-n", str(ep)], check=False).returncode == 0

    data_dir = tmp_path / "data"
    env = dict(os.environ)
    env.update(
        {
            "INSTANCE_DATA_DIR": str(data_dir),
            "APP_SECRET_KEY": "explicit-user-secret-must-not-be-overwritten-123456",
            "TOKEN_ENCRYPTION_KEY": "",
            "RUN_DB_MIGRATIONS": "false",
        }
    )
    proc = subprocess.run(
        ["sh", str(ep), "sh", "-c", "printf '%s|%s' \"$APP_SECRET_KEY\" \"$TOKEN_ENCRYPTION_KEY\""],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    out_secret, out_enc = proc.stdout.split("|", 1)
    assert out_secret == "explicit-user-secret-must-not-be-overwritten-123456"
    assert len(out_enc) == 64


@pytest.mark.asyncio
async def test_m3_health_secrets_hardened_and_enriched_deliveries_api() -> None:
    _reset_db()
    run_safe_migrate(SA_V114, target_revision="head")

    settings = Settings(
        app_env="production",
        database_url=SA_V114,
        app_secret_key="prod-v114-strong-random-jwt-secret-key-at-least-48-chars",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        cipher = app.state.container.cipher
        async with db.session() as session:
            admin = User(
                id="u-v114-adm",
                github_id=914001,
                github_login="v114-admin",
                role=UserRole.ADMIN.value,
            )
            session.add(admin)
            await session.flush()

            ch = NotificationChannel(
                id="ch-v114-slack",
                name="Eng Alerts Slack",
                channel_type="slack",
                encrypted_target_url=cipher.encrypt(
                    "https://hooks.slack.com/services/T1/B1/X1",
                    associated_data="notify:ch-v114-slack",
                ),
                events_json=["review_draft_ready"],
                enabled=True,
            )
            session.add(ch)
            await session.flush()

            session.add_all(
                [
                    NotificationDelivery(
                        channel_id="ch-v114-slack",
                        event_type="review_draft_ready",
                        idempotency_key="ch-v114-slack:run-ok",
                        status="SENT",
                        http_status=200,
                    ),
                    NotificationDelivery(
                        channel_id="ch-v114-slack",
                        event_type="budget_alert",
                        idempotency_key="ch-v114-slack:run-fail",
                        status="FAILED",
                        http_status=503,
                        error_message="HTTP 503: upstream timeout",
                    ),
                ]
            )
            await session.flush()

        jwt_tok = create_session_token(
            user_id="u-v114-adm",
            github_login="v114-admin",
            secret_key=settings.app_secret_key,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            health = await client.get("/api/health")
            assert health.status_code == 200
            assert health.json()["version"] == CORE_VERSION
            assert health.json()["secrets_hardened"] is True

            deliv = await client.get(
                "/api/notifications/deliveries",
                headers={"Authorization": f"Bearer {jwt_tok}"},
            )
            assert deliv.status_code == 200
            rows = deliv.json()["deliveries"]
            assert len(rows) == 2
            assert all(r["channel_name"] == "Eng Alerts Slack" for r in rows)
            assert all(r["channel_type"] == "slack" for r in rows)
            statuses = {r["status"] for r in rows}
            assert statuses == {"SENT", "FAILED"}
