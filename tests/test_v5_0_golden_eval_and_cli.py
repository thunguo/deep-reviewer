"""DeepReviewer v5.0 Slice 3 tests: Dual-Mode Golden Eval Harness, Baseline Delta & `deepreviewer eval` CLI."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.agent.golden_eval import (
    compute_prf,
    score_predictions_against_case,
)
from reviewer_core.cli.main import main as cli_main
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    DatabaseManager,
    FindingResolutionStatus,
    FindingStatus,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    User,
)

PG_URL = os.getenv(
    "DEEPREVIEWER_TEST_PG_URL",
    "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer",
)


def test_golden_eval_scoring_and_cli_local_dataset(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    scored = score_predictions_against_case(
        predicted=[
            {"rule_id": "no-print", "file_path": "pkg/a.py", "line_start": 4, "title": "Avoid print"},
            {"rule_id": "noisy-rule", "file_path": "pkg/b.py", "line_start": 10, "title": "False alarm"},
        ],
        expected_tp=[
            {"rule_id": "no-print", "file_path": "pkg/a.py", "line_start": 5, "title": "Avoid print"},
            {"rule_id": "sec-1", "file_path": "pkg/c.py", "line_start": 9, "title": "SQL injection"},
        ],
        expected_fp=[
            {"rule_id": "noisy-rule", "file_path": "pkg/b.py", "line_start": 10, "title": "False alarm"},
        ],
    )
    assert scored["tp_hits"] == 1
    assert scored["fp_hits"] == 1
    assert scored["fn_misses"] == 1
    p, r, f1 = compute_prf(1, 1, 1)
    assert p == 0.5 and r == 0.5 and f1 == 0.5

    # End-to-end `deepreviewer eval --dataset ... --checks-yaml ... --format json`
    dataset_file = tmp_path / "golden.json"
    dataset_file.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "pr_number": 10,
                        "pr_title": "Debug print leak",
                        "raw_diff": (
                            "diff --git a/src/app.py b/src/app.py\n"
                            "--- a/src/app.py\n+++ b/src/app.py\n"
                            "@@ -1,1 +1,2 @@\n"
                            " def run():\n"
                            "+    print('leaked')\n"
                        ),
                        "expected_tp": [
                            {"rule_id": "POLICY-no-print", "file_path": "src/app.py", "line_start": 2, "title": "No print"}
                        ],
                        "expected_fp": [],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    checks_file = tmp_path / "checks.yaml"
    checks_file.write_text(
        "version: 1\nchecks:\n  - id: no-print\n    type: added_line_regex\n    severity: P1\n"
        "    paths: ['src/**/*.py']\n    pattern: 'print\\('\n    title: 'No print'\n",
        encoding="utf-8",
    )
    rc = cli_main(
        [
            "eval",
            "--dataset",
            str(dataset_file),
            "--checks-yaml",
            str(checks_file),
            "--format",
            "json",
        ]
    )
    assert rc == 0
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["ok"] is True
    assert out_json["tp_hits"] == 1
    assert out_json["f1_score"] == 1.0


@pytest.mark.asyncio
async def test_golden_eval_api_curate_pin_and_baseline_delta(tmp_path: Path) -> None:
    settings = Settings(
        database_url=PG_URL,
        workspace_root=str(tmp_path / "ws"),
        mirror_root=str(tmp_path / "mirrors"),
        enable_dev_auth=True,
        sub2api_api_key="",
    )
    app = create_app(settings=settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/auth/dev-login",
                json={"github_login": "v5_eval_admin", "role": "admin", "seed_demo_data": False},
            )
            assert login.status_code == 200
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            db = DatabaseManager(PG_URL)
            try:
                async with db.session() as sess:
                    user = (
                        await sess.execute(
                            User.__table__.select().where(User.github_login == "v5_eval_admin")
                        )
                    ).first()
                    assert user is not None
                    uid = user.id
                    ts = int(datetime.now(UTC).timestamp())
                    repo = Repository(
                        tenant_id=uid,
                        owner="v5eval",
                        name=f"evalrepo-{ts}",
                        full_name=f"v5eval/evalrepo-{ts}",
                        default_branch="main",
                        pack_id="generic",
                        is_community_shared=True,
                    )
                    sess.add(repo)
                    await sess.flush()

                    run = ReviewRun(
                        tenant_id=uid,
                        repository_id=repo.id,
                        pr_number=701,
                        pr_title="Checkout debug print",
                        pr_author="v5_eval_admin",
                        head_sha="701aaa",
                        raw_diff=(
                            "diff --git a/pkg/checkout.py b/pkg/checkout.py\n"
                            "--- a/pkg/checkout.py\n+++ b/pkg/checkout.py\n"
                            "@@ -1,1 +1,2 @@\n"
                            " def checkout():\n"
                            "+    print('debug')\n"
                        ),
                        status=ReviewStatus.COMPLETED.value,
                        completed_at=datetime.now(UTC),
                    )
                    sess.add(run)
                    await sess.flush()

                    tp_f = ReviewFinding(
                        review_run_id=run.id,
                        tenant_id=uid,
                        rule_id="POLICY-no-print",
                        severity="P1",
                        title="No print statements",
                        body_markdown="Use logger",
                        file_path="pkg/checkout.py",
                        line_start=2,
                        status=FindingStatus.PUBLISHED.value,
                        resolution_status=FindingResolutionStatus.ADDRESSED.value,
                    )
                    sess.add(tp_f)
                    await sess.flush()
                    repo_id = repo.id

                # 1. Auto-curate Golden Cases from PostgreSQL ground truth
                cur_resp = await client.post(f"/api/repos/{repo_id}/eval/curate", headers=headers)
                assert cur_resp.status_code == 200
                assert cur_resp.json()["curated_count"] == 1
                case_id = cur_resp.json()["cases"][0]["id"]

                # 2. Pin the Golden Case
                pin_resp = await client.patch(
                    f"/api/repos/{repo_id}/eval/cases/{case_id}",
                    headers=headers,
                    json={"is_pinned": True},
                )
                assert pin_resp.status_code == 200
                assert pin_resp.json()["case"]["is_pinned"] is True

                # 3. Baseline $0 Policy Eval (empty checks_yaml -> 0 TP hits, F1=0.0)
                run1_resp = await client.post(
                    f"/api/repos/{repo_id}/eval/run",
                    headers=headers,
                    json={"mode": "policy_zero_cost", "candidate_label": "Baseline Empty", "checks_yaml": ""},
                )
                assert run1_resp.status_code == 200
                r1 = run1_resp.json()["run"]
                assert r1["f1_score"] == 0.0
                assert r1["baseline_f1"] is None

                # 4. Candidate $0 Policy Eval with `no-print` rule -> F1 jumps to 1.0 (+1.0 delta!)
                good_yaml = (
                    "version: 1\nchecks:\n  - id: no-print\n    type: added_line_regex\n"
                    "    severity: P1\n    paths: ['pkg/**/*.py']\n    pattern: 'print\\('\n"
                    "    title: 'No print statements'\n"
                )
                run2_resp = await client.post(
                    f"/api/repos/{repo_id}/eval/run",
                    headers=headers,
                    json={
                        "mode": "policy_zero_cost",
                        "candidate_label": "With no-print check",
                        "checks_yaml": good_yaml,
                    },
                )
                assert run2_resp.status_code == 200
                r2 = run2_resp.json()["run"]
                assert r2["tp_hits"] == 1
                assert r2["f1_score"] == 1.0
                assert r2["baseline_f1"] == 0.0
                assert r2["delta_f1"] == 1.0
            finally:
                await db.close()
