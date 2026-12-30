"""DeepReviewer v1.8 M2 tests: Alembic 0006 checks_yaml migration, profile validation API, and .deepreviewer.zip export."""

from __future__ import annotations

import io
import zipfile

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from pack_sdk.checks_engine import DEFAULT_CHECKS_YAML_TEMPLATE
from reviewer_core.config import Settings
from reviewer_core.persistence import DatabaseManager, Repository, User, UserRole
from reviewer_core.persistence.safe_migrate import resolve_alembic_ini, run_safe_migrate
from reviewer_core.security import create_session_token

PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_CHK = "deepreviewer_v18_checks_test"
SA_CHK = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_CHK}"


def _reset_db(name: str = DB_CHK) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


def test_alembic_0006_upgrade_and_downgrade_roundtrip() -> None:
    _reset_db()
    res = run_safe_migrate(SA_CHK, target_revision="0006_v1_8_checks_yaml")
    assert res.current_revision == "0006_v1_8_checks_yaml"

    ini_path = resolve_alembic_ini()
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", SA_CHK)
    command.downgrade(cfg, "0005_v1_7_api_tokens")

    res2 = run_safe_migrate(SA_CHK, target_revision="0006_v1_8_checks_yaml")
    assert res2.previous_revision == "0005_v1_7_api_tokens"
    assert res2.current_revision == "0006_v1_8_checks_yaml"


@pytest.mark.asyncio
async def test_profile_checks_yaml_validation_save_and_zip_export() -> None:
    _reset_db()
    run_safe_migrate(SA_CHK, target_revision="head")

    settings = Settings(
        database_url=SA_CHK,
        app_secret_key="test-v18-secret-key-at-least-32-bytes",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        async with db.session() as session:
            user = User(
                id="u-chk-1",
                github_id=888001,
                github_login="rules-admin",
                role=UserRole.ADMIN.value,
            )
            session.add(user)
            await session.flush()
            repo = Repository(
                id="repo-chk-1",
                tenant_id=user.id,
                owner="acme",
                name="payments",
                full_name="acme/payments",
                default_branch="main",
            )
            session.add(repo)
            await session.flush()

        jwt_tok = create_session_token(
            user_id="u-chk-1",
            github_login="rules-admin",
            secret_key=settings.app_secret_key,
        )
        headers = {"Authorization": f"Bearer {jwt_tok}"}

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Invalid checks_yaml MUST be rejected with 400
            bad_resp = await client.put(
                "/api/repos/repo-chk-1/profile",
                headers=headers,
                json={
                    "pack_yaml": "",
                    "rubric_md": "",
                    "checks_yaml": "version: 1\nchecks:\n  - id: bad\n    type: added_line_regex\n    title: bad\n    pattern: '[invalid'\n",
                    "skills_json": [],
                },
            )
            assert bad_resp.status_code == 400
            assert "Invalid checks.yaml" in bad_resp.text

            # 2. Valid checks_yaml saves cleanly & roundtrips in GET
            good_resp = await client.put(
                "/api/repos/repo-chk-1/profile",
                headers=headers,
                json={
                    "pack_yaml": "id: payments\nname: Payments Pack\ndescription: Payments rules\n",
                    "rubric_md": "# Payments Rubric\n",
                    "checks_yaml": DEFAULT_CHECKS_YAML_TEMPLATE,
                    "skills_json": [],
                },
            )
            assert good_resp.status_code == 200, good_resp.text
            assert "no-debug-print" in good_resp.json()["profile"]["checks_yaml"]

            get_resp = await client.get("/api/repos/repo-chk-1/profile", headers=headers)
            assert get_resp.status_code == 200
            assert "guard-migrations" in get_resp.json()["profile"]["checks_yaml"]
            assert "version: 1" in get_resp.json()["profile"]["default_checks_yaml_template"]

            # 3. Export .deepreviewer.zip includes `.deepreviewer/checks.yaml`
            zip_resp = await client.get("/api/repos/repo-chk-1/profile/export", headers=headers)
            assert zip_resp.status_code == 200
            with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
                names = set(zf.namelist())
                assert ".deepreviewer/checks.yaml" in names
                assert ".deepreviewer/pack.yaml" in names
                assert "block-private-keys" in zf.read(".deepreviewer/checks.yaml").decode("utf-8")
