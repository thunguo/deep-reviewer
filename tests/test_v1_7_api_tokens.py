"""DeepReviewer v1.7 M2 tests: Personal API Tokens (drv_...), Zero-Trust HTTP guardrails, AuditLog, and Alembic 0005."""

from __future__ import annotations

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import Settings
from reviewer_core.persistence import ApiToken, AuditLog, DatabaseManager, User, UserRole
from reviewer_core.persistence.safe_migrate import resolve_alembic_ini, run_safe_migrate
from reviewer_core.security import create_session_token
from sqlalchemy import select

PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_TOK = "deepreviewer_v17_tokens_test"
SA_TOK = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_TOK}"


def _reset_db(name: str = DB_TOK) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


def test_alembic_0005_upgrade_and_downgrade_roundtrip() -> None:
    _reset_db()
    res = run_safe_migrate(SA_TOK, target_revision="0005_v1_7_api_tokens")
    assert res.current_revision == "0005_v1_7_api_tokens"

    # Downgrade to 0004 and upgrade back to 0005
    ini_path = resolve_alembic_ini()
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", SA_TOK)
    command.downgrade(cfg, "0004_v1_6_gitlab_resilience")
    res_up = run_safe_migrate(SA_TOK, target_revision="0005_v1_7_api_tokens")
    assert res_up.previous_revision == "0004_v1_6_gitlab_resilience"
    assert res_up.current_revision == "0005_v1_7_api_tokens"


@pytest.mark.asyncio
async def test_personal_api_token_lifecycle_and_zero_trust_guardrails() -> None:
    _reset_db()
    run_safe_migrate(SA_TOK, target_revision="head")

    settings = Settings(
        database_url=SA_TOK,
        app_secret_key="test-v17-secret-key",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        async with db.session() as session:
            user = User(
                id="u-tok-1",
                github_id=777001,
                github_login="dev-mcp-user",
                role=UserRole.ADMIN.value,
            )
            session.add(user)
            await session.flush()

        session_jwt = create_session_token(
            user_id="u-tok-1",
            github_login="dev-mcp-user",
            secret_key=settings.app_secret_key,
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Create a personal API token via interactive session JWT
            create_resp = await client.post(
                "/api/auth/api-tokens",
                headers={"Authorization": f"Bearer {session_jwt}"},
                json={"name": "Cursor MacBook", "scopes": ["read", "review", "triage", "merge"]},
            )
            assert create_resp.status_code == 200, create_resp.text
            payload = create_resp.json()
            raw_token = payload["token"]
            token_meta = payload["api_token"]
            assert raw_token.startswith("drv_")
            assert token_meta["token_prefix"] == raw_token[:12]
            # "merge" scope MUST be stripped by sanitizer
            assert "merge" not in token_meta["scopes"]
            assert set(token_meta["scopes"]) == {"read", "review", "triage"}

            # 2. List tokens — must NEVER return raw secret or hash
            list_resp = await client.get(
                "/api/auth/api-tokens",
                headers={"Authorization": f"Bearer {session_jwt}"},
            )
            assert list_resp.status_code == 200
            tokens = list_resp.json()["tokens"]
            assert len(tokens) == 1
            assert raw_token not in list_resp.text
            assert "token_hash" not in tokens[0]

            # 3. Authenticate read endpoint with `Authorization: Bearer drv_...`
            prs_resp = await client.get(
                "/api/prs",
                headers={"Authorization": f"Bearer {raw_token}"},
            )
            assert prs_resp.status_code == 200, prs_resp.text

            # 4. Zero-Trust HTTP guardrails: drv_... MUST get 403 on human-only forge writes & token creation
            for method, path, body in [
                ("POST", "/api/prs/nonexistent/merge", {"merge_method": "squash"}),
                ("POST", "/api/prs/nonexistent/approve", {"body": "LGTM"}),
                ("POST", "/api/prs/nonexistent/ci/approve", {}),
                ("POST", "/api/prs/nonexistent/conflicts/c1/push-branch", {}),
                ("POST", "/api/reviews/nonexistent/publish", {"finding_ids": []}),
                ("POST", "/api/conflicts/c1/publish", {"comment_body": "patch"}),
                ("POST", "/api/auth/api-tokens", {"name": "escalated"}),
                ("DELETE", f"/api/auth/api-tokens/{token_meta['id']}", None),
            ]:
                resp = await client.request(
                    method,
                    path,
                    headers={"Authorization": f"Bearer {raw_token}"},
                    json=body,
                )
                assert resp.status_code == 403, f"Expected 403 for {method} {path}, got {resp.status_code}"

            # 5. Revoke token using interactive session JWT
            del_resp = await client.delete(
                f"/api/auth/api-tokens/{token_meta['id']}",
                headers={"Authorization": f"Bearer {session_jwt}"},
            )
            assert del_resp.status_code == 200
            assert del_resp.json()["api_token"]["active"] is False

            # 6. Revoked token MUST immediately return 401
            after_revoke = await client.get(
                "/api/prs",
                headers={"Authorization": f"Bearer {raw_token}"},
            )
            assert after_revoke.status_code == 401

        # 7. Verify DB persistence (no plaintext stored, last_used_at set, AuditLog recorded)
        async with db.session() as session:
            tok_row = await session.get(ApiToken, token_meta["id"])
            assert tok_row is not None
            assert tok_row.token_hash != raw_token
            assert tok_row.last_used_at is not None
            assert tok_row.revoked_at is not None
            audits = list(
                (
                    await session.execute(
                        select(AuditLog)
                        .where(AuditLog.resource_type == "api_token")
                        .order_by(AuditLog.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            assert [a.action for a in audits] == ["api_token.create", "api_token.revoke"]
