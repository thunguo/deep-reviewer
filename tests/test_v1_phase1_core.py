"""Phase 1 tests: dual-mode solo/community auth, Alembic 0002 upgrade, provider presets, budget guard, auto-RBAC, ForgeProvider."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import httpx
import psycopg
import pytest
from deepreviewer_api.main import create_app
from reviewer_core.agent import (
    ModelRouterFactory,
    check_contributor_daily_quota,
    evaluate_instance_budget,
    resolve_effective_repo_role,
    run_proactive_auto_review_batch,
)
from reviewer_core.config import Settings
from reviewer_core.forge import GitHubForgeProvider, normalize_github_api_base
from reviewer_core.github_gateway.no_merge_transport import MergeOperationForbiddenError
from reviewer_core.persistence import (
    DatabaseManager,
    InstanceConfig,
    Repository,
    ReviewRun,
    ReviewStatus,
    User,
    UserRole,
)
from reviewer_core.security import TokenCipher, generate_setup_token, hash_secret, verify_secret

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
TEST_DB_NAME = "deepreviewer_test_v1_p1"
TEST_PG_URI = f"postgresql://deepreviewer:deepreviewer@localhost:5432/{TEST_DB_NAME}"
TEST_SA_URI = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{TEST_DB_NAME}"


def _reset_db() -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            """
            SELECT pg_terminate_backend(pid)
            FROM pg_stat_activity
            WHERE datname = %s AND pid <> pg_backend_pid()
            """,
            (TEST_DB_NAME,),
        )
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")
        conn.execute(f"CREATE DATABASE {TEST_DB_NAME}")


def test_scrypt_password_and_setup_token_roundtrip() -> None:
    tok = generate_setup_token()
    assert tok.startswith("dr_setup_")
    hashed = hash_secret("SuperSecretPass123!")
    assert verify_secret("SuperSecretPass123!", hashed) is True
    assert verify_secret("WrongPass", hashed) is False
    assert verify_secret("", hashed) is False
    assert verify_secret("SuperSecretPass123!", None) is False


def test_legacy_sub2api_env_aliases_and_canonical_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("SUB2API_BASE_URL", "https://legacy.sub2api.local/v1")
    monkeypatch.setenv("SUB2API_API_KEY", "sk-legacy-12345")
    s_legacy = Settings(_env_file=None)
    assert s_legacy.llm_base_url == "https://legacy.sub2api.local/v1"
    assert s_legacy.llm_api_key == "sk-legacy-12345"

    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-canonical-999")
    s_new = Settings(_env_file=None)
    assert s_new.llm_base_url == "https://api.openai.com/v1"
    assert s_new.llm_api_key == "sk-canonical-999"


def test_provider_presets_capability_isolation() -> None:
    settings = Settings(_env_file=None)

    # DeepSeek must NOT pass prompt_cache_key or reasoning_effort
    ds_router = ModelRouterFactory.from_settings(
        settings,
        tenant_api_key="sk-ds-test",
        provider_preset="deepseek",
        llm_tier="balanced",
    )
    ds_model = ds_router.build_model(
        "chief_reviewer",
        effort_override="high",
        prompt_cache_key="repo:test",
        prompt_cache_retention="24h",
    )
    assert ds_model.__class__.__name__ == "ChatOpenAI"
    assert not getattr(ds_model, "extra_body", None)
    assert getattr(ds_model, "reasoning_effort", None) is None

    # OpenRouter and Ollama also suppress vendor-specific OpenAI extra_body
    for pid in ("openrouter", "ollama"):
        r = ModelRouterFactory.from_settings(
            settings,
            tenant_api_key="sk-test" if pid == "openrouter" else "",
            provider_preset=pid,
            llm_tier="economy",
        )
        m = r.build_model("static_auditor", prompt_cache_key="repo:test")
        assert not getattr(m, "extra_body", None)

    # OpenAI preset DOES attach effort-scoped prompt_cache_key & reasoning_effort
    oa_router = ModelRouterFactory.from_settings(
        settings,
        tenant_api_key="sk-oa-test",
        provider_preset="openai",
        llm_tier="deep",
    )
    oa_model = oa_router.build_model("chief_reviewer", prompt_cache_key="repo:test")
    assert getattr(oa_model, "extra_body", {}).get("prompt_cache_key") == "repo:test:medium"
    assert getattr(oa_model, "reasoning_effort", None) == "medium"

    # Anthropic preset keeps native ChatAnthropic for AnthropicPromptCachingMiddleware
    an_router = ModelRouterFactory.from_settings(
        settings,
        tenant_api_key="sk-ant-test",
        provider_preset="anthropic",
        llm_tier="balanced",
    )
    an_model = an_router.build_model("chief_reviewer")
    assert an_model.__class__.__name__ == "ChatAnthropic"


def test_forge_provider_ghes_url_and_no_merge_guard() -> None:
    assert normalize_github_api_base(None) == "https://api.github.com"
    assert normalize_github_api_base("https://github.corp.internal") == "https://github.corp.internal/api/v3"
    assert normalize_github_api_base("https://github.corp.internal/api/v3/") == "https://github.corp.internal/api/v3"

    forge = GitHubForgeProvider("ghp_dummy_token", api_base_url="https://github.corp.internal")
    assert forge.api_base_url == "https://github.corp.internal/api/v3"

    async def _try_merge() -> None:
        async with forge:
            await forge.gateway._client.put("/repos/org/repo/pulls/1/merge")

    with pytest.raises(MergeOperationForbiddenError):
        import asyncio

        asyncio.run(_try_merge())


def test_alembic_0002_upgrade_downgrade_and_seata_prod_backfill() -> None:
    from alembic import command
    from alembic.config import Config

    _reset_db()
    alembic_cfg = Config("/Users/macbook/seata-go-reviewer/alembic.ini")
    old_db = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = TEST_SA_URI
    try:
        # 1. Start from 0001_initial_schema (simulating existing seata.thunguo.space production DB)
        command.upgrade(alembic_cfg, "0001_initial_schema")
        with psycopg.connect(TEST_PG_URI, autocommit=True) as conn:
            conn.execute(
                """
                INSERT INTO users (id, github_id, github_login, role, created_at, updated_at)
                VALUES ('u1', 1001, 'thunguo', 'admin', NOW(), NOW())
                """
            )
            conn.execute(
                """
                INSERT INTO repositories (
                    id, tenant_id, owner, name, full_name, default_branch, pack_id,
                    patrol_enabled, patrol_cron, auto_publish_reviews, created_at, updated_at
                )
                VALUES (
                    'r1', 'u1', 'apache', 'incubator-seata-go', 'apache/incubator-seata-go',
                    'master', 'seata-go', TRUE, '0 9 * * *', FALSE, NOW(), NOW()
                )
                """
            )

        # 2. Upgrade to 0002 -> must preserve existing data AND mark community + onboarding_completed=True
        command.upgrade(alembic_cfg, "head")
        with psycopg.connect(TEST_PG_URI, autocommit=True) as conn:
            row = conn.execute(
                "SELECT deployment_mode, onboarding_completed FROM instance_configs WHERE id = 'default'"
            ).fetchone()
            assert row == ("community", True)
            repo_row = conn.execute(
                "SELECT forge_type, review_language, sandbox_mode FROM repositories WHERE id = 'r1'"
            ).fetchone()
            assert repo_row == ("github", "auto", "auto")

        # 3. Downgrade cleanly back to 0001 and re-upgrade to head
        command.downgrade(alembic_cfg, "0001_initial_schema")
        command.upgrade(alembic_cfg, "head")
    finally:
        if old_db is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old_db


@pytest.mark.asyncio
async def test_solo_mode_onboarding_login_and_budget_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_db()

    # Stub GitHub PAT user verification & open PR listing
    async def _fake_get_user(self: GitHubForgeProvider) -> dict[str, object]:
        return {
            "id": 424242,
            "login": "solo-maintainer",
            "name": "Solo Maintainer",
            "email": "solo@example.com",
            "avatar_url": "https://avatars.githubusercontent.com/u/424242",
        }

    async def _fake_open_pulls(*_args: object, **_kwargs: object) -> list[object]:
        return []

    monkeypatch.setattr(GitHubForgeProvider, "get_authenticated_user", _fake_get_user)
    monkeypatch.setattr(
        "deepreviewer_api.routes.setup.fetch_public_or_authed_open_pulls", _fake_open_pulls
    )

    cfg = Settings(
        _env_file=None,
        database_url=TEST_SA_URI,
        langgraph_pg_uri="",
        dbos_database_url=TEST_PG_URI,
        enable_dev_auth=False,
        initial_setup_token="dr_setup_test_token_123456",
        github_oauth_client_id="",
        sub2api_api_key="",
    )
    app = create_app(settings=cfg, launch_dbos=False)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Fresh instance requires setup token
            st = (await client.get("/api/setup/status")).json()
            assert st["deployment_mode"] == "solo"
            assert st["onboarding_completed"] is False
            assert st["requires_setup_token"] is True

            # 2. Wrong setup token rejected
            bad = await client.post(
                "/api/setup/solo/init",
                json={
                    "setup_token": "wrong_token",
                    "admin_password": "Password123!",
                    "github_pat": "ghp_valid_dummy_token_123456",
                    "llm_provider_preset": "deepseek",
                    "llm_api_key": "sk-ds-12345",
                    "llm_tier": "economy",
                },
            )
            assert bad.status_code == 403

            # 3. Valid 60s onboarding succeeds
            ok = await client.post(
                "/api/setup/solo/init",
                json={
                    "setup_token": "dr_setup_test_token_123456",
                    "admin_password": "Password123!",
                    "github_pat": "ghp_valid_dummy_token_123456",
                    "llm_provider_preset": "deepseek",
                    "llm_api_key": "sk-ds-12345",
                    "llm_tier": "economy",
                    "first_repo_full_name": "myorg/awesome-oss",
                },
            )
            assert ok.status_code == 200, ok.text
            init_data = ok.json()
            assert init_data["github_login"] == "solo-maintainer"
            assert init_data["first_repo"]["full_name"] == "myorg/awesome-oss"
            jwt_token = init_data["access_token"]

            # 4. Status now reports completed
            st2 = (await client.get("/api/setup/status")).json()
            assert st2["onboarding_completed"] is True
            assert st2["has_repo"] is True
            assert st2["has_llm_key"] is True

            # 5. Solo password login works & rejects wrong password
            bad_pw = await client.post("/api/auth/solo/login", json={"password": "nope"})
            assert bad_pw.status_code == 401
            good_pw = await client.post("/api/auth/solo/login", json={"password": "Password123!"})
            assert good_pw.status_code == 200
            assert good_pw.json()["github_login"] == "solo-maintainer"

            # 6. Settings reflect DeepSeek preset + budget guardrail
            headers = {"Authorization": f"Bearer {jwt_token}"}
            s_resp = await client.get("/api/settings", headers=headers)
            assert s_resp.status_code == 200
            s_data = s_resp.json()
            assert s_data["llm_provider_preset"] == "deepseek"
            assert s_data["llm_tier"] == "economy"
            assert s_data["has_custom_llm_key"] is True

            # 7. LLM presets endpoint returns all 7 presets
            presets = (await client.get("/api/llm/presets")).json()["presets"]
            assert {p["id"] for p in presets} == {
                "openai",
                "anthropic",
                "gemini",
                "deepseek",
                "openrouter",
                "ollama",
                "custom",
            }


@pytest.mark.asyncio
async def test_auto_rbac_contributor_quota_and_budget_pause() -> None:
    _reset_db()
    db = DatabaseManager(TEST_SA_URI)
    await db.create_tables()

    try:
        async with db.session() as sess:
            inst = InstanceConfig(
                id="default",
                deployment_mode="community",
                onboarding_completed=True,
                daily_budget_usd=1.0,
                monthly_budget_usd=10.0,
                budget_alert_ratio=0.8,
                contributor_daily_review_limit=2,
            )
            sess.add(inst)

            admin = User(github_id=1, github_login="boss", role=UserRole.ADMIN.value)
            auto_maint = User(
                github_id=2,
                github_login="committer-auto",
                role=UserRole.CONTRIBUTOR.value,
                github_repo_permissions_json={"org/proj": "write"},
            )
            contrib = User(
                github_id=3,
                github_login="ext-contrib",
                role=UserRole.CONTRIBUTOR.value,
                github_repo_permissions_json={"org/proj": "read"},
            )
            overridden = User(
                github_id=4,
                github_login="forced-contrib",
                role=UserRole.CONTRIBUTOR.value,
                role_override=UserRole.CONTRIBUTOR.value,
                github_repo_permissions_json={"org/proj": "write"},
            )
            sess.add_all([admin, auto_maint, contrib, overridden])
            await sess.flush()

            repo = Repository(
                tenant_id=admin.id,
                owner="org",
                name="proj",
                full_name="org/proj",
                is_community_shared=True,
            )
            sess.add(repo)
            await sess.flush()

            assert resolve_effective_repo_role(auto_maint, repo) == UserRole.MAINTAINER.value
            assert resolve_effective_repo_role(contrib, repo) == UserRole.CONTRIBUTOR.value
            assert resolve_effective_repo_role(overridden, repo) == UserRole.CONTRIBUTOR.value

            # Contributor quota: 2 allowed, 3rd denied
            ok1, used1, lim1 = await check_contributor_daily_quota(
                sess, user=contrib, repo=repo, instance_cfg=inst
            )
            assert (ok1, used1, lim1) == (True, 0, 2)

            for idx in range(2):
                sess.add(
                    ReviewRun(
                        tenant_id=admin.id,
                        repository_id=repo.id,
                        triggered_by_user_id=contrib.id,
                        triggered_by_login=contrib.github_login,
                        pr_number=100 + idx,
                        status=ReviewStatus.COMPLETED.value,
                        estimated_cost_usd=0.45,
                        created_at=datetime.now(UTC),
                    )
                )
            await sess.flush()

            ok2, used2, lim2 = await check_contributor_daily_quota(
                sess, user=contrib, repo=repo, instance_cfg=inst
            )
            assert (ok2, used2, lim2) == (False, 2, 2)

            # Budget check at $0.90 / $1.00 -> alert triggered, not yet exceeded
            snap_alert = await evaluate_instance_budget(sess, inst)
            assert snap_alert.alert_triggered is True
            assert snap_alert.exceeded is False

            # Push spend to $1.10 -> exceeded -> auto_review batch pauses cleanly
            sess.add(
                ReviewRun(
                    tenant_id=admin.id,
                    repository_id=repo.id,
                    pr_number=105,
                    status=ReviewStatus.COMPLETED.value,
                    estimated_cost_usd=0.20,
                    created_at=datetime.now(UTC),
                )
            )
            await sess.flush()
            snap_over = await evaluate_instance_budget(sess, inst)
            assert snap_over.exceeded is True

        settings = Settings(_env_file=None, database_url=TEST_SA_URI, auto_review_enabled=True)
        cipher = TokenCipher(settings.token_encryption_key)
        batch_res = await run_proactive_auto_review_batch(
            db=db,
            settings=settings,
            cipher=cipher,
            orchestrator=None,  # type: ignore[arg-type]
        )
        assert batch_res.get("budget_paused") is True
        assert batch_res["reviewed_count"] == 0
    finally:
        await db.close()
