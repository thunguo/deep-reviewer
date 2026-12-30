"""DeepReviewer v1.16.0 tests:
- Repository self-service webhook secret rotation, clearing, auto-review & contributor quota persistence
- Review Run report export (Markdown, SARIF 2.1.0, JSON) with FALSE_POSITIVE/DISMISSED filtering & RBAC
- Release workflow CLI wheel packaging contract & Quickstart Compose RPM env passthrough
"""

from __future__ import annotations

from pathlib import Path

import httpx
import psycopg
import pytest
import yaml
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    AuditLog,
    DatabaseManager,
    FindingResolutionStatus,
    FindingStatus,
    MergeVerdict,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    User,
    UserRole,
)
from reviewer_core.persistence.safe_migrate import run_safe_migrate
from reviewer_core.security import TokenCipher, create_session_token
from sqlalchemy import select

from reviewer_core import __version__ as CORE_VERSION

REPO_ROOT = Path(__file__).resolve().parents[1]
PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_V116 = "deepreviewer_v116_test"
SA_V116 = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_V116}"


def _reset_db(name: str = DB_V116) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


@pytest.mark.asyncio
async def test_v1_16_webhook_secret_rotation_quota_and_review_export() -> None:
    assert tuple(int(p) for p in CORE_VERSION.split(".")) >= (1, 16, 0)
    _reset_db(DB_V116)
    run_safe_migrate(SA_V116)

    settings = Settings(database_url=SA_V116)
    cipher = TokenCipher(settings.token_encryption_key)

    db = DatabaseManager(SA_V116)
    await db.create_tables()
    async with db.session() as session:
        admin = User(
            github_id=9916001,
            github_login="admin_v116",
            role=UserRole.ADMIN.value,
            is_local_solo_owner=True,
        )
        contrib = User(
            github_id=9916002,
            github_login="contrib_v116",
            role=UserRole.CONTRIBUTOR.value,
        )
        session.add(admin)
        session.add(contrib)
        await session.flush()

        repo_gh = Repository(
            tenant_id=admin.id,
            owner="acme",
            name="gateway",
            full_name="acme/gateway",
            forge_type="github",
            is_community_shared=True,
        )
        repo_gl = Repository(
            tenant_id=admin.id,
            owner="acme/platform",
            name="billing",
            full_name="acme/platform/billing",
            forge_type="gitlab",
            is_community_shared=True,
        )
        session.add(repo_gh)
        session.add(repo_gl)
        await session.flush()

        run_other = ReviewRun(
            tenant_id=admin.id,
            repository_id=repo_gh.id,
            pr_number=42,
            pr_title="feat: harden tx retry loop",
            pr_author="someone_else",
            base_branch="main",
            head_sha="abcdef1234567890",
            status=ReviewStatus.COMPLETED.value,
            merge_verdict=MergeVerdict.NEEDS_AUTHOR_CHANGES.value,
            scorecard_json={"distributed_tx_safety": 92, "ci_health": 88},
            summary_markdown="Looks solid overall; fix one nil guard.",
            estimated_cost_usd=0.042,
        )
        run_own = ReviewRun(
            tenant_id=admin.id,
            repository_id=repo_gh.id,
            pr_number=43,
            pr_title="fix: contributor own PR",
            pr_author="contrib_v116",
            base_branch="main",
            head_sha="1122334455667788",
            status=ReviewStatus.COMPLETED.value,
            merge_verdict=MergeVerdict.READY_TO_MERGE.value,
            summary_markdown="Clean fix.",
        )
        session.add(run_other)
        session.add(run_own)
        await session.flush()

        session.add_all(
            [
                ReviewFinding(
                    review_run_id=run_other.id,
                    tenant_id=admin.id,
                    rule_id="TX-NIL-GUARD",
                    severity="P0",
                    category="correctness",
                    title="Missing nil check before commit",
                    body_markdown="Dereferencing `ctx` may panic when timeout fires.",
                    file_path="pkg/tx/retry.go",
                    line_start=48,
                    line_end=52,
                    suggested_code="if ctx == nil { return ErrNilContext }",
                    status=FindingStatus.PENDING.value,
                    resolution_status=FindingResolutionStatus.OPEN.value,
                ),
                ReviewFinding(
                    review_run_id=run_other.id,
                    tenant_id=admin.id,
                    rule_id="STYLE-NOISE",
                    severity="P2",
                    category="style",
                    title="Minor naming nit",
                    body_markdown="False positive finding.",
                    file_path="pkg/tx/retry.go",
                    line_start=12,
                    line_end=12,
                    status=FindingStatus.FALSE_POSITIVE.value,
                    resolution_status=FindingResolutionStatus.FALSE_POSITIVE.value,
                ),
                ReviewFinding(
                    review_run_id=run_other.id,
                    tenant_id=admin.id,
                    rule_id="DISMISSED-RULE",
                    severity="P1",
                    category="maintainability",
                    title="Dismissed item",
                    body_markdown="Dismissed by maintainer.",
                    file_path="pkg/tx/retry.go",
                    line_start=20,
                    line_end=20,
                    status=FindingStatus.DISMISSED.value,
                    resolution_status=FindingResolutionStatus.WONT_FIX.value,
                ),
            ]
        )
        await session.flush()

        admin_id = admin.id
        contrib_id = contrib.id
        repo_gh_id = repo_gh.id
        repo_gl_id = repo_gl.id
        run_other_id = run_other.id
        run_own_id = run_own.id
    await db.close()

    admin_headers = {
        "Authorization": f"Bearer {create_session_token(user_id=admin_id, github_login='admin_v116', secret_key=settings.app_secret_key)}"
    }
    contrib_headers = {
        "Authorization": f"Bearer {create_session_token(user_id=contrib_id, github_login='contrib_v116', secret_key=settings.app_secret_key)}"
    }

    app = create_app(settings=settings)
    async with LifespanManager(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1. Non-admin cannot rotate webhook secret
            forbid = await client.post(
                f"/api/repos/{repo_gh_id}/webhook-secret/rotate",
                headers=contrib_headers,
            )
            assert forbid.status_code == 403

            # 2. Admin rotates webhook secret on GitHub & GitLab repos
            rot_gh = await client.post(
                f"/api/repos/{repo_gh_id}/webhook-secret/rotate",
                headers=admin_headers,
                json={"enable_webhook": True},
            )
            assert rot_gh.status_code == 200
            rot_body = rot_gh.json()
            assert rot_body["ok"] is True
            assert rot_body["webhook_secret"].startswith("drwh_")
            assert len(rot_body["webhook_secret"]) >= 60
            assert rot_body["webhook_path"] == "/api/webhooks/github"
            assert rot_body["repository"]["has_webhook_secret"] is True
            assert rot_body["repository"]["webhook_enabled"] is True

            rot_gl = await client.post(
                f"/api/repos/{repo_gl_id}/webhook-secret/rotate",
                headers=admin_headers,
            )
            assert rot_gl.status_code == 200
            assert rot_gl.json()["webhook_path"] == "/api/webhooks/gitlab"

            # Verify ciphertext decrypts back to the exact generated secret & audit log exists
            async with app.state.container.db.session() as check_sess:
                db_repo = await check_sess.get(Repository, repo_gh_id)
                assert db_repo is not None and db_repo.encrypted_webhook_secret
                assert (
                    cipher.decrypt(
                        db_repo.encrypted_webhook_secret, associated_data="repo:acme/gateway"
                    )
                    == rot_body["webhook_secret"]
                )
                audit_rows = (
                    await check_sess.execute(
                        select(AuditLog).where(AuditLog.action == "WEBHOOK_SECRET_ROTATED")
                    )
                ).scalars().all()
                assert len(audit_rows) >= 2

            # 3. PATCH auto_review_enabled, contributor_daily_limit set/clear, clear_webhook_secret
            p1 = await client.patch(
                f"/api/repos/{repo_gh_id}",
                headers=admin_headers,
                json={"auto_review_enabled": False, "contributor_daily_limit": 7},
            )
            assert p1.status_code == 200
            assert p1.json()["repository"]["auto_review_enabled"] is False
            assert p1.json()["repository"]["contributor_daily_limit"] == 7

            p2 = await client.patch(
                f"/api/repos/{repo_gh_id}",
                headers=admin_headers,
                json={"clear_contributor_daily_limit": True, "clear_webhook_secret": True},
            )
            assert p2.status_code == 200
            assert p2.json()["repository"]["contributor_daily_limit"] is None
            assert p2.json()["repository"]["has_webhook_secret"] is False

            # 4. Review Export: Markdown, SARIF 2.1.0, JSON (filtered vs include_dismissed)
            md_res = await client.get(
                f"/api/reviews/{run_other_id}/export?format=markdown",
                headers=admin_headers,
            )
            assert md_res.status_code == 200
            assert "text/markdown" in md_res.headers["content-type"]
            assert ".md" in md_res.headers["content-disposition"]
            assert "Missing nil check before commit" in md_res.text
            assert "False positive finding" not in md_res.text
            assert "Dismissed item" not in md_res.text

            sarif_res = await client.get(
                f"/api/reviews/{run_other_id}/export?format=sarif",
                headers=admin_headers,
            )
            assert sarif_res.status_code == 200
            sarif_obj = sarif_res.json()
            assert sarif_obj["version"] == "2.1.0"
            assert sarif_obj["runs"][0]["tool"]["driver"]["version"] == CORE_VERSION
            assert len(sarif_obj["runs"][0]["results"]) == 1
            assert sarif_obj["runs"][0]["results"][0]["ruleId"] == "TX-NIL-GUARD"

            json_active = await client.get(
                f"/api/reviews/{run_other_id}/export?format=json",
                headers=admin_headers,
            )
            assert json_active.status_code == 200
            assert json_active.json()["findings_count"] == 1

            json_all = await client.get(
                f"/api/reviews/{run_other_id}/export?format=json&include_dismissed=true",
                headers=admin_headers,
            )
            assert json_all.status_code == 200
            assert json_all.json()["findings_count"] == 3

            # 5. Contributor RBAC: blocked on someone else's PR, allowed on own PR
            contrib_other = await client.get(
                f"/api/reviews/{run_other_id}/export?format=markdown",
                headers=contrib_headers,
            )
            assert contrib_other.status_code == 403

            contrib_own = await client.get(
                f"/api/reviews/{run_own_id}/export?format=markdown",
                headers=contrib_headers,
            )
            assert contrib_own.status_code == 200
            assert "contributor own PR" in contrib_own.text


def test_v1_16_release_cli_wheels_and_quickstart_contract() -> None:
    rel_yml = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "release-images.yml").read_text(encoding="utf-8")
    )
    assert rel_yml["permissions"]["contents"] == "write"
    assert "build-cli-wheels" in rel_yml["jobs"]
    wheel_steps = rel_yml["jobs"]["build-cli-wheels"]["steps"]
    step_blob = "\n".join(str(s.get("run", "")) + str(s.get("uses", "")) for s in wheel_steps)
    assert "uv build --package pack-sdk" in step_blob
    assert "uv build --package reviewer-core" in step_blob
    assert "SHA256SUMS.txt" in step_blob
    assert "softprops/action-gh-release@v2" in step_blob

    qs = yaml.safe_load(
        (REPO_ROOT / "docker-compose.quickstart.yml").read_text(encoding="utf-8")
    )
    api_env = qs["services"]["api"]["environment"]
    assert "LLM_INTERACTIVE_RPM" in api_env
    assert "LLM_HEAVY_RPM" in api_env
