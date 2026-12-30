"""v3.2 Copilot Side Panel /ask context & bilingual synergy tests."""

from __future__ import annotations

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import Settings
from reviewer_core.persistence.safe_migrate import run_safe_migrate

DB_V32 = "deepreviewer_test_v3_2_copilot"
ADMIN_PG = "postgresql://deepreviewer:deepreviewer@127.0.0.1:5432/postgres"
SA_V32 = f"postgresql+psycopg://deepreviewer:deepreviewer@127.0.0.1:5432/{DB_V32}"


def _reset_db(name: str) -> None:
    with psycopg.connect(ADMIN_PG, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


@pytest.mark.asyncio
async def test_copilot_ask_bilingual_and_focused_context() -> None:
    _reset_db(DB_V32)
    run_safe_migrate(SA_V32)

    settings = Settings(
        database_url=SA_V32,
        enable_dev_auth=True,
        deployment_mode="community",
        sub2api_api_key="",
        llm_api_key="",
    )
    app = create_app(settings=settings)
    async with LifespanManager(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            login = await client.post(
                "/api/auth/dev-login",
                json={"github_login": "seata-admin", "seed_demo_data": True},
            )
            assert login.status_code == 200
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            prs = (await client.get("/api/prs", headers=headers)).json()["prs"]
            pr1299 = next(p for p in prs if p["pr_number"] == 1299)
            detail = (await client.get(f"/api/prs/{pr1299['id']}", headers=headers)).json()
            run_id = detail["active_review"]["id"]
            finding = detail["active_review"]["findings"][0]

            # 1. English response with focused finding + file + CI context
            en_resp = await client.post(
                f"/api/prs/{pr1299['id']}/ask",
                headers=headers,
                json={
                    "question": "Explain the root cause and fix",
                    "run_id": run_id,
                    "response_language": "en",
                    "context_finding_ids": [finding["id"]],
                    "context_files": [finding["file_path"]],
                    "context_ci_checks": ["build (go1.20.14)"],
                },
            )
            assert en_resp.status_code == 200
            en_body = en_resp.json()
            assert en_body["ok"] is True
            assert "Grounded review analysis" in en_body["answer_markdown"]
            assert "Focused files" in en_body["answer_markdown"]
            assert finding["rule_id"] in en_body["answer_markdown"]
            assert en_body["question_event"]["payload"]["response_language"] == "en"
            assert len(en_body["question_event"]["payload"]["context_labels"]) >= 2
            assert (
                en_body["reply_event"]["payload"]["answer_markdown"]
                == en_body["answer_markdown"]
            )

            # 2. Chinese response with legacy payload (100% backward compatibility)
            zh_resp = await client.post(
                f"/api/prs/{pr1299['id']}/ask",
                headers=headers,
                json={
                    "question": "请解释这次报错的根本原因",
                    "run_id": run_id,
                },
            )
            assert zh_resp.status_code == 200
            zh_body = zh_resp.json()
            assert "代码与 CI 诊断分析" in zh_body["answer_markdown"]
            assert zh_body["reply_event"]["payload"]["response_language"] == "zh"

            # 3. Unreviewed PR (#1302) works cleanly without an existing review run
            pr1302 = next(p for p in prs if p["pr_number"] == 1302)
            unrev_resp = await client.post(
                f"/api/prs/{pr1302['id']}/ask",
                headers=headers,
                json={
                    "question": "Summarize the key changes in this PR",
                    "response_language": "en",
                },
            )
            assert unrev_resp.status_code == 200
            unrev_body = unrev_resp.json()
            assert unrev_body["ok"] is True
            assert "Grounded review analysis" in unrev_body["answer_markdown"]
            assert unrev_body["question_event"] is None
