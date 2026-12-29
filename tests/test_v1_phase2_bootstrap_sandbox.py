"""Phase 2 tests: .deepreviewer/ + AGENTS.md priority loading, AI Auto-Bootstrap, declarative patrol norms, and 3-tier adaptive sandbox."""

from __future__ import annotations

import io
import json
import subprocess
import zipfile
from pathlib import Path

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from deepreviewer_worker.workflows import PatrolService
from reviewer_core.agent.repo_bootstrap import (
    BOOTSTRAP_MAX_BUDGET_USD,
    RepoBootstrapWorkflow,
    build_deepreviewer_zip,
)
from reviewer_core.config import Settings
from reviewer_core.github_gateway import PullRequestSnapshot
from reviewer_core.persistence import Repository, User
from reviewer_core.sandbox import (
    LocalWorktreeRuntime,
    ReadonlyNoSandboxBackend,
    detect_sandbox_plan,
)
from reviewer_core.security import TokenCipher

from pack_sdk import PackRegistry

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
P2_DB_NAME = "deepreviewer_v1_phase2_test"
P2_PG_URI = f"postgresql://deepreviewer:deepreviewer@localhost:5432/{P2_DB_NAME}"
P2_SA_URI = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{P2_DB_NAME}"


def _reset_db(db_name: str = P2_DB_NAME) -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(f"DROP DATABASE IF EXISTS {db_name}")
        conn.execute(f"CREATE DATABASE {db_name}")


def test_pack_resolution_priority_and_agents_md_injection(tmp_path: Path) -> None:
    """Verify strict priority: repo_config (.deepreviewer/) > bootstrapped > builtin_pack > generic, plus AGENTS.md."""
    packs_dir = Path(__file__).resolve().parent.parent / "packs"
    registry = PackRegistry(packs_dir)

    # 1. Generic fallback for unknown repo + AGENTS.md injection
    repo_wt = tmp_path / "demo-wt"
    repo_wt.mkdir()
    (repo_wt / "AGENTS.md").write_text("# Repo Rules\nAlways validate inputs.\n", encoding="utf-8")
    p_generic = registry.resolve_effective_pack("acme/demo-app", worktree_path=repo_wt)
    assert p_generic.source == "generic"
    assert p_generic.pack_id == "generic"
    assert "Always validate inputs." in p_generic.extra_instructions

    # 2. Builtin pack (seata-go) wins over generic
    p_builtin = registry.resolve_effective_pack("apache/incubator-seata-go", worktree_path=repo_wt)
    assert p_builtin.source == "builtin_pack"
    assert p_builtin.pack_id == "seata-go"
    assert "Always validate inputs." in p_builtin.extra_instructions

    # 3. Bootstrapped profile wins over builtin pack
    bootstrapped = {
        "pack_yaml": "id: custom-boot\nname: Bootstrapped Pack\ndescription: From DB\n",
        "rubric_md": "# Bootstrapped Rubric\n",
        "skills_json": [
            {
                "name": "boot-skill",
                "description": "Boot skill desc",
                "path_triggers": ["**/*.py"],
                "content": "# Boot skill body",
            }
        ],
    }
    p_boot = registry.resolve_effective_pack(
        "apache/incubator-seata-go",
        worktree_path=repo_wt,
        bootstrapped_profile=bootstrapped,
        profile_cache_dir=tmp_path / "profile_cache",
    )
    assert p_boot.source == "bootstrapped"
    assert p_boot.pack_id == "custom-boot"
    assert len(p_boot.skills) == 1
    assert p_boot.skills[0].name == "boot-skill"

    # 4. Repo-local `.deepreviewer/` wins over EVERYTHING (including bootstrapped & builtin)
    dr_dir = repo_wt / ".deepreviewer"
    (dr_dir / "skills" / "local-rule").mkdir(parents=True)
    (dr_dir / "pack.yaml").write_text(
        "id: repo-local-pack\nname: Local Repo Pack\ndescription: Checked into repo\n",
        encoding="utf-8",
    )
    (dr_dir / "rubric.md").write_text("# Local Rubric\n", encoding="utf-8")
    (dr_dir / "skills" / "local-rule" / "SKILL.md").write_text(
        "---\nname: local-rule\ndescription: Repo local rule\nmetadata:\n  path_triggers: ['src/**']\n---\n\n# Body\n",
        encoding="utf-8",
    )
    p_repo = registry.resolve_effective_pack(
        "apache/incubator-seata-go",
        worktree_path=repo_wt,
        bootstrapped_profile=bootstrapped,
        profile_cache_dir=tmp_path / "profile_cache",
    )
    assert p_repo.source == "repo_config"
    assert p_repo.pack_id == "repo-local-pack"
    assert len(p_repo.skills) == 1
    assert p_repo.skills[0].name == "local-rule"
    assert "Always validate inputs." in p_repo.extra_instructions


@pytest.mark.asyncio
async def test_repo_bootstrap_workflow_and_api_export_zip(tmp_path: Path) -> None:
    """Verify RepoBootstrapWorkflow static+git scan, <=$0.30 cap, API edit/save, and .deepreviewer.zip export."""
    _reset_db()

    # Create a real local Python+TS sample git repository with fix commits
    sample_repo = tmp_path / "sample-py-repo"
    sample_repo.mkdir()
    (sample_repo / "pyproject.toml").write_text("[project]\nname='sample'\n", encoding="utf-8")
    (sample_repo / "ruff.toml").write_text("line-length = 100\n", encoding="utf-8")
    (sample_repo / ".github" / "workflows").mkdir(parents=True)
    (sample_repo / ".github" / "workflows" / "ci.yml").write_text("name: CI\n", encoding="utf-8")
    (sample_repo / "AGENTS.md").write_text("# Guidelines\nKeep handlers async.\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(sample_repo), "init", "-q"], check=True)
    subprocess.run(
        ["git", "-C", str(sample_repo), "config", "user.email", "dev@example.com"], check=True
    )
    subprocess.run(["git", "-C", str(sample_repo), "config", "user.name", "Dev"], check=True)
    subprocess.run(["git", "-C", str(sample_repo), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(sample_repo), "commit", "-q", "-m", "fix: avoid blocking IO in async route"],
        check=True,
    )

    # Direct workflow check
    wf = RepoBootstrapWorkflow()
    res = await wf.run(
        repo_full_name="acme/sample-py",
        repo_path=sample_repo,
        use_live_llm=False,
    )
    assert "python" in res.detected_languages
    assert res.recommended_sandbox_image == "python:3.12-slim"
    assert res.estimated_cost_usd <= BOOTSTRAP_MAX_BUDGET_USD
    assert len(res.skills_json) >= 2
    assert "ci.yml" in res.detected_ci_files
    assert "ruff.toml" in res.detected_linters

    # Zip builder check
    raw_zip = build_deepreviewer_zip(
        pack_yaml=res.pack_yaml,
        rubric_md=res.rubric_md,
        skills_json=res.skills_json,
    )
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        names = set(zf.namelist())
        assert ".deepreviewer/pack.yaml" in names
        assert ".deepreviewer/rubric.md" in names
        assert any(n.startswith(".deepreviewer/skills/") and n.endswith("/SKILL.md") for n in names)

    # Full API lifecycle check: POST /bootstrap -> GET /profile -> PUT /profile -> GET /profile/export
    settings = Settings(
        database_url=P2_SA_URI,
        langgraph_pg_uri=P2_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "ws",
        git_mirror_root_dir=tmp_path / "mirrors",
        enable_dev_auth=True,
        admin_github_logins="repo-admin",
        llm_api_key="",
    )
    app = create_app(
        settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False
    )
    async with LifespanManager(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "repo-admin", "seed_demo_data": False},
                )
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {tok}"}

            repo_resp = await client.post(
                "/api/repos",
                headers=headers,
                json={"full_name": "acme/sample-py"},
            )
            assert repo_resp.status_code in {200, 201}, repo_resp.text
            repo_id = repo_resp.json()["repository"]["id"]

            boot_resp = await client.post(
                f"/api/repos/{repo_id}/bootstrap",
                headers=headers,
                json={"use_live_llm": False, "local_repo_path": str(sample_repo)},
            )
            assert boot_resp.status_code == 200, boot_resp.text
            boot_data = boot_resp.json()
            assert boot_data["ok"] is True
            assert boot_data["estimated_cost_usd"] <= BOOTSTRAP_MAX_BUDGET_USD
            assert boot_data["profile"]["effective_pack_source"] == "bootstrapped"

            # Edit & save custom rubric
            put_resp = await client.put(
                f"/api/repos/{repo_id}/profile",
                headers=headers,
                json={
                    "pack_yaml": boot_data["profile"]["pack_yaml"],
                    "rubric_md": "# Edited Rubric\nEnforce strict typing.\n",
                    "skills_json": boot_data["profile"]["skills_json"],
                },
            )
            assert put_resp.status_code == 200, put_resp.text
            assert "Enforce strict typing." in put_resp.json()["profile"]["rubric_md"]

            # Export zip via API
            exp_resp = await client.get(
                f"/api/repos/{repo_id}/profile/export", headers=headers
            )
            assert exp_resp.status_code == 200
            assert exp_resp.headers["content-type"] == "application/zip"
            with zipfile.ZipFile(io.BytesIO(exp_resp.content)) as zf:
                assert "Enforce strict typing." in zf.read(".deepreviewer/rubric.md").decode("utf-8")


@pytest.mark.asyncio
async def test_declarative_patrol_norms_no_seata_hardcoding(tmp_path: Path) -> None:
    """PatrolService checks release-note & WIP norms declaratively from pack.manifest.norm_rules."""
    _reset_db()
    settings = Settings(
        database_url=P2_SA_URI,
        langgraph_pg_uri=P2_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "ws",
        git_mirror_root_dir=tmp_path / "mirrors",
        enable_dev_auth=True,
        admin_github_logins="patrol-admin",
    )
    app = create_app(
        settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False
    )
    async with LifespanManager(app):
        container = app.state.container
        patrol = PatrolService(
            pack_registry=container.pack_registry, cipher=TokenCipher(settings.token_encryption_key)
        )
        sample_pr = PullRequestSnapshot(
            number=42,
            title="[WIP] Add retry logic",
            body="No release-note block at all",
            author="alice",
            state="open",
            merged=False,
            draft=False,
            base_branch="main",
            base_sha="base000",
            head_branch="feat/retry",
            head_sha="abc1234",
            html_url="https://github.com/acme/generic-repo/pull/42",
            mergeable=True,
            mergeable_state="clean",
        )
        async with container.db.session() as sess:
            owner_user = User(github_id=99001, github_login="patrol-admin", name="Patrol Admin", role="admin")
            sess.add(owner_user)
            await sess.flush()

            generic_repo = Repository(
                tenant_id=owner_user.id,
                owner="acme",
                name="generic-repo",
                full_name="acme/generic-repo",
                clone_url="https://github.com/acme/generic-repo.git",
                pack_id="generic",
            )
            seata_repo = Repository(
                tenant_id=owner_user.id,
                owner="apache",
                name="incubator-seata-go",
                full_name="apache/incubator-seata-go",
                clone_url="https://github.com/apache/incubator-seata-go.git",
                pack_id="seata-go",
            )
            sess.add_all([generic_repo, seata_repo])
            await sess.flush()

            rep_gen = await patrol.run_patrol_for_repo(
                sess, repository=generic_repo, mock_prs=[sample_pr]
            )
            assert rep_gen.missing_release_note_count == 0
            assert "MISSING_RELEASE_NOTE" not in rep_gen.items_json[0]["risk_flags"]

            rep_seata = await patrol.run_patrol_for_repo(
                sess, repository=seata_repo, mock_prs=[sample_pr]
            )
            assert rep_seata.missing_release_note_count == 1
            assert "MISSING_RELEASE_NOTE" in rep_seata.items_json[0]["risk_flags"]
            assert "WIP_BLOCKED" in rep_seata.items_json[0]["risk_flags"]


def test_three_tier_adaptive_sandbox_and_readonly_backend(tmp_path: Path) -> None:
    """Verify Tier 1 (custom/devcontainer), Tier 2 (Go/Rust/Python/Node/Java + quotas), and Tier 3 (readonly_no_sandbox)."""
    # Tier 1: devcontainer.json takes priority over language auto-detect
    dc_repo = tmp_path / "dc-repo"
    (dc_repo / ".devcontainer").mkdir(parents=True)
    (dc_repo / "go.mod").write_text("module example.com/dc\n", encoding="utf-8")
    (dc_repo / ".devcontainer" / "devcontainer.json").write_text(
        json.dumps({"image": "mcr.microsoft.com/devcontainers/go:1.22"}), encoding="utf-8"
    )
    p1 = detect_sandbox_plan(dc_repo, repo_sandbox_mode="auto", docker_available=True)
    assert p1.mode == "custom_image"
    assert p1.image == "mcr.microsoft.com/devcontainers/go:1.22"

    # Tier 2: Auto-detection across 5 stacks with strict resource quotas
    cases = [
        ("go-app", "go.mod", "golang:1.22-alpine"),
        ("rust-app", "Cargo.toml", "rust:1.82-slim"),
        ("py-app", "pyproject.toml", "python:3.12-slim"),
        ("node-app", "package.json", "node:22-slim"),
        ("java-app", "pom.xml", "maven:3.9-eclipse-temurin-21-alpine"),
    ]
    for dirname, manifest, expected_image in cases:
        d = tmp_path / dirname
        d.mkdir()
        (d / manifest).write_text("dummy\n", encoding="utf-8")
        plan = detect_sandbox_plan(d, repo_sandbox_mode="auto", docker_available=True)
        assert plan.mode == "auto_detected"
        assert plan.image == expected_image
        assert plan.mem_limit == "1536m"
        assert plan.nano_cpus == 1_500_000_000
        assert plan.pids_limit == 256

    # Tier 3: Docker unavailable OR explicit readonly_no_sandbox
    p_nodocker = detect_sandbox_plan(
        tmp_path / "go-app", repo_sandbox_mode="auto", docker_available=False
    )
    assert p_nodocker.mode == "readonly_no_sandbox"
    assert p_nodocker.image == "none"

    p_explicit = detect_sandbox_plan(
        tmp_path / "go-app", repo_sandbox_mode="readonly_no_sandbox", docker_available=True
    )
    assert p_explicit.mode == "readonly_no_sandbox"

    # ReadonlyNoSandboxBackend enforces strict read-only boundary
    ro_dir = tmp_path / "ro-wt"
    ro_dir.mkdir()
    (ro_dir / "hello.txt").write_text("world\n", encoding="utf-8")
    backend = ReadonlyNoSandboxBackend(workspace_id="ws-ro-1", worktree_path=ro_dir)

    ok_res = backend.execute("ls -la")
    assert ok_res.exit_code == 0
    assert "hello.txt" in ok_res.output

    blocked_rm = backend.execute("rm -f hello.txt")
    assert blocked_rm.exit_code == 126
    assert (ro_dir / "hello.txt").exists()

    blocked_chain = backend.execute("ls && echo hacked > evil.txt")
    assert blocked_chain.exit_code == 126
    assert not (ro_dir / "evil.txt").exists()

    upload_res = backend.upload_files([("/workspace/repo/evil.txt", b"nope")])
    assert upload_res[0].error == "permission_denied"
    assert not (ro_dir / "evil.txt").exists()
