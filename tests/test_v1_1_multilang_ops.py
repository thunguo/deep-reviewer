"""v1.1 M2 tests: 5-language universal preflight, universal risk tiering, large-PR ranking/chunking, stale-run recovery, CLI reset-password, and repo Memory GET/PUT."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.cli import regenerate_solo_setup_token, reset_solo_admin_password
from deepreviewer_api.main import create_app
from reviewer_core.agent import (
    build_pr_review_plan,
    rank_and_chunk_large_diff,
    recover_stale_review_runs,
    try_acquire_pr_review_advisory_lock,
)
from reviewer_core.config import Settings
from reviewer_core.persistence import InstanceConfig, Repository, ReviewRun, ReviewStatus, User
from reviewer_core.sandbox import (
    LocalWorktreeRuntime,
    LocalWorktreeSandbox,
    build_universal_preflight_plan,
    run_universal_preflight,
)
from reviewer_core.security import verify_secret

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
M2_DB_NAME = "deepreviewer_v1_1_m2_test"
M2_PG_URI = f"postgresql://deepreviewer:deepreviewer@localhost:5432/{M2_DB_NAME}"
M2_SA_URI = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{M2_DB_NAME}"


def _reset_db(db_name: str = M2_DB_NAME) -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(f"DROP DATABASE IF EXISTS {db_name}")
        conn.execute(f"CREATE DATABASE {db_name}")


def test_universal_five_language_preflight_plans_and_python_exec(tmp_path: Path) -> None:
    """Verify automatic preflight planning for Go, Python, TS, Rust, Java + pack.yaml overrides + live Python py_compile execution."""
    # Custom pack override takes top priority
    custom = build_universal_preflight_plan(
        worktree_path=tmp_path,
        changed_paths=["a.py"],
        custom_commands=["make lint", "make test"],
    )
    assert custom.source == "pack_custom"
    assert custom.commands == ["make lint", "make test"]

    # Go
    go_dir = tmp_path / "go_repo"
    go_dir.mkdir()
    (go_dir / "go.mod").write_text("module demo\n", encoding="utf-8")
    p_go = build_universal_preflight_plan(worktree_path=go_dir, changed_paths=["pkg/auth/jwt.go"])
    assert p_go.language == "go" and any("go vet" in c for c in p_go.commands)

    # Python (live run inside LocalWorktreeSandbox!)
    py_dir = tmp_path / "py_repo"
    py_dir.mkdir()
    (py_dir / "good.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    p_py = build_universal_preflight_plan(worktree_path=py_dir, changed_paths=["good.py"])
    assert p_py.language == "python"
    sb = LocalWorktreeSandbox(workspace_id="ws-py", worktree_path=py_dir)
    res_ok = run_universal_preflight(sb, p_py)
    assert res_ok.passed is True

    (py_dir / "broken.py").write_text("def oops(:\n    pass\n", encoding="utf-8")
    p_bad = build_universal_preflight_plan(worktree_path=py_dir, changed_paths=["broken.py"])
    res_bad = run_universal_preflight(sb, p_bad)
    assert res_bad.passed is False

    # TypeScript / Rust / Java plans
    for lang, manifest, changed, keyword in [
        ("typescript", "tsconfig.json", ["src/app.ts"], "tsc --noEmit"),
        ("rust", "Cargo.toml", ["src/lib.rs"], "cargo check"),
        ("java", "pom.xml", ["src/Main.java"], "mvn"),
    ]:
        d = tmp_path / f"repo_{lang}"
        d.mkdir()
        (d / manifest).write_text("x\n", encoding="utf-8")
        plan = build_universal_preflight_plan(worktree_path=d, changed_paths=changed)
        assert plan.language == lang
        assert any(keyword in c for c in plan.commands)


def test_universal_risk_tiering_and_large_pr_priority_chunking() -> None:
    """Non-Seata security/auth/SQL PRs rank as high-risk, and large PRs emit an overflow manifest instead of silent tail drop."""
    sec_diff = (
        "diff --git a/src/auth/jwt_middleware.py b/src/auth/jwt_middleware.py\n"
        "--- a/src/auth/jwt_middleware.py\n"
        "+++ b/src/auth/jwt_middleware.py\n"
        "@@ -1,3 +1,8 @@\n"
        "+import hmac\n"
        "+def verify(tok):\n"
        "+    return hmac.compare_digest(tok, 'x')\n"
    )
    plan = build_pr_review_plan(
        pack_id="generic",
        changed_paths=["src/auth/jwt_middleware.py"],
        diff_chars=len(sec_diff),
        has_conflict=False,
        ci_summary={"failing_count": 0},
        static_findings_count=0,
        raw_diff=sec_diff,
        preflight_passed=True,
    )
    assert plan.tier in {"tier2_standard", "tier3_core_tx"}

    # Construct a large PR with docs first, security file at the very end -> ranker MUST put security file into primary_diff!
    big_docs = (
        "diff --git a/docs/guide.md b/docs/guide.md\n"
        "--- a/docs/guide.md\n"
        "+++ b/docs/guide.md\n"
        "@@ -1,1 +1,100 @@\n"
        + "".join(f"+documentation line {i} padding text here\n" for i in range(120))
    )
    big_test = (
        "diff --git a/tests/test_ui.py b/tests/test_ui.py\n"
        "--- a/tests/test_ui.py\n"
        "+++ b/tests/test_ui.py\n"
        "@@ -1,1 +1,100 @@\n"
        + "".join(f"+assert {i} == {i}\n" for i in range(120))
    )
    bundle = rank_and_chunk_large_diff(
        big_docs + big_test + sec_diff,
        max_primary_chars=2500,
    )
    assert bundle.was_chunked is True
    assert "src/auth/jwt_middleware.py" in bundle.included_files
    assert "src/auth/jwt_middleware.py" in bundle.primary_diff
    assert "docs/guide.md" in bundle.overflow_files
    assert "docs/guide.md" in bundle.overflow_index_markdown


@pytest.mark.asyncio
async def test_stale_run_recovery_advisory_lock_cli_reset_and_repo_memory_api(
    tmp_path: Path,
) -> None:
    """Verify DB stale-run auto-recovery, PG advisory lock, Solo CLI password reset/setup token, and GET/PUT /api/repos/{id}/memory."""
    _reset_db()
    settings = Settings(
        database_url=M2_SA_URI,
        langgraph_pg_uri=M2_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "ws",
        git_mirror_root_dir=tmp_path / "mirrors",
        enable_dev_auth=True,
        admin_github_logins="ops-admin",
    )
    app = create_app(
        settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False
    )

    async with LifespanManager(app):
        container = app.state.container

        # 1. Stale RUNNING review run (>20m old) auto-recovers to FAILED; recent RUNNING run stays RUNNING
        async with container.db.session() as sess:
            u = User(github_id=77001, github_login="ops-admin", name="Ops", role="admin")
            sess.add(u)
            await sess.flush()
            repo = Repository(
                tenant_id=u.id,
                owner="acme",
                name="ops-app",
                full_name="acme/ops-app",
                clone_url="https://github.com/acme/ops-app.git",
            )
            sess.add(repo)
            await sess.flush()

            old_ts = datetime.now(UTC) - timedelta(minutes=35)
            stale_run = ReviewRun(
                tenant_id=u.id,
                repository_id=repo.id,
                pr_number=1,
                pr_title="Old stuck run",
                pr_author="dev",
                pr_url="https://github.com/acme/ops-app/pull/1",
                status=ReviewStatus.RUNNING.value,
                started_at=old_ts,
                created_at=old_ts,
            )
            fresh_run = ReviewRun(
                tenant_id=u.id,
                repository_id=repo.id,
                pr_number=2,
                pr_title="Fresh run",
                pr_author="dev",
                pr_url="https://github.com/acme/ops-app/pull/2",
                status=ReviewStatus.RUNNING.value,
                started_at=datetime.now(UTC),
            )
            sess.add_all([stale_run, fresh_run])
            await sess.flush()

            # PG advisory lock succeeds
            assert (
                await try_acquire_pr_review_advisory_lock(
                    sess, repository_id=repo.id, pr_number=1
                )
                is True
            )

            recovered = await recover_stale_review_runs(sess, timeout_minutes=20)
            assert stale_run.id in recovered
            assert fresh_run.id not in recovered
            assert stale_run.status == ReviewStatus.FAILED.value
            assert fresh_run.status == ReviewStatus.RUNNING.value
            repo_id = repo.id

        # 2. Repo Memory GET / PUT API
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "ops-admin", "seed_demo_data": False},
                )
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {tok}"}

            put_mem = await client.put(
                f"/api/repos/{repo_id}/memory",
                headers=headers,
                json={"content": "- Ignore generated protobuf files under gen/\n"},
            )
            assert put_mem.status_code == 200, put_mem.text

            get_mem = await client.get(f"/api/repos/{repo_id}/memory", headers=headers)
            assert get_mem.status_code == 200
            assert "Ignore generated protobuf files" in get_mem.json()["content"]

        # 3. Solo CLI reset-password & regenerate-setup-token
        assert await reset_solo_admin_password(database_url=M2_SA_URI, new_password="NewStrongPassword!99") is True
        async with container.db.session() as sess:
            cfg = await sess.get(InstanceConfig, "default")
            assert cfg is not None
            assert verify_secret("NewStrongPassword!99", cfg.solo_password_hash) is True

        new_tok = await regenerate_solo_setup_token(database_url=M2_SA_URI)
        assert new_tok.startswith("dr_setup_")
        async with container.db.session() as sess:
            cfg2 = await sess.get(InstanceConfig, "default")
            assert cfg2 is not None
            assert cfg2.onboarding_completed is False
            assert verify_secret(new_tok, cfg2.setup_token_hash) is True
