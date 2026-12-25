"""Real PostgreSQL 16 + LangGraph Postgres + DBOS 3.9 + Real Docker Isolated-Pod Sandbox + Seata-Go Bug PR Replay E2E tests."""

from __future__ import annotations

import hashlib
import hmac
import json
import subprocess
import time
import uuid
from pathlib import Path

import docker
import httpx
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from deepreviewer_worker.workflows import DBOSRuntimeController, PatrolService
from pack_sdk.models import SidecarProfileSpec, SidecarServiceSpec
from reviewer_core.config import Settings
from reviewer_core.persistence import DatabaseManager, LangGraphPersistence
from reviewer_core.sandbox import (
    DockerIsolatedPodRuntime,
    GitMirrorWorktreeManager,
    LocalWorktreeRuntime,
    WorkspaceLifecycleService,
)
from reviewer_core.security import TokenCipher

from pack_sdk import PackRegistry

PG_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/deepreviewer"
PG_SQLALCHEMY_URI = "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer"
LOCAL_SEATA_REPO = Path("/Users/macbook/seata-go-reviewer/repos/incubator-seata-go")


@pytest.mark.asyncio
async def test_real_postgres_langgraph_checkpointer_store_and_dbos(tmp_path: Path) -> None:
    """Verify real PostgreSQL 16 with LangGraph AsyncPostgresSaver/Store and DBOS 3.9 launch."""
    persistence = LangGraphPersistence(PG_URI)
    await persistence.setup()
    assert persistence.is_postgres is True

    ns = ("memories", "test-tenant", "apache/incubator-seata-go")
    await persistence.store.aput(ns, "AGENTS.md", {"content": "# Lesson: always use errors.As\n", "encoding": "utf-8"})
    item = await persistence.store.aget(ns, "AGENTS.md")
    assert item is not None
    assert "errors.As" in item.value["content"]
    await persistence.close()

    # Verify DBOS 3.9 real initialization & dynamic schedules against PostgreSQL
    settings = Settings(
        database_url=PG_SQLALCHEMY_URI,
        langgraph_pg_uri=PG_URI,
        dbos_database_url=PG_URI,
        workspace_root_dir=tmp_path / "ws",
        git_mirror_root_dir=tmp_path / "mirrors",
    )
    db = DatabaseManager(PG_SQLALCHEMY_URI)
    git_mgr = GitMirrorWorktreeManager(tmp_path / "mirrors", tmp_path / "ws")
    lifecycle = WorkspaceLifecycleService(git_manager=git_mgr, runtime=LocalWorktreeRuntime())
    patrol = PatrolService(pack_registry=PackRegistry(settings.packs_dir), cipher=TokenCipher(settings.token_encryption_key))
    controller = DBOSRuntimeController(settings)
    try:
        launched = await controller.init_and_launch_async(
            db=db,
            lifecycle=lifecycle,
            patrol_service=patrol,
            cipher=TokenCipher(settings.token_encryption_key),
        )
        assert launched is True
        assert controller.review_queue is not None
    finally:
        controller.shutdown()
        await db.close()


def test_real_docker_isolated_pod_sandbox_sidecar_suspend_resume_destroy(tmp_path: Path) -> None:
    """Real Docker Isolated-Pod test: zero docker.sock, zero secrets, shared 127.0.0.1 sidecar, suspend -> resume -> destroy."""
    wt_dir = tmp_path / "repo"
    wt_dir.mkdir(parents=True)
    (wt_dir / "hello.txt").write_text("seata-go-isolated-pod\n", encoding="utf-8")

    runtime = DockerIsolatedPodRuntime(pause_image="alpine:3.20", fallback_image="python:3.12-slim")
    ws_id = f"e2e-{uuid.uuid4().hex[:8]}"
    handle = runtime.provision(
        workspace_id=ws_id,
        worktree_path=wt_dir,
        image="python:3.12-slim",
        extra_env={
            "SAFE_VAR": "ok",
            "GITHUB_TOKEN": "gho_must_not_leak",
            "SUB2API_API_KEY": "sk_must_not_leak",
        },
    )
    try:
        sandbox = runtime.get_sandbox_backend(handle)

        # 1. Verify mounted worktree + zero docker.sock + zero secret leakage
        res = sandbox.execute(
            "cat /workspace/repo/hello.txt && test ! -e /var/run/docker.sock && env",
            timeout=30,
        )
        assert res.exit_code == 0, res.output
        assert "seata-go-isolated-pod" in res.output
        assert "SAFE_VAR=ok" in res.output
        assert "gho_must_not_leak" not in res.output
        assert "sk_must_not_leak" not in res.output

        # 2. Verify BaseSandbox upload_files / download_files
        up = sandbox.upload_files([("/workspace/repo/probe.txt", b"pod-check-ok")])
        assert up[0].error is None
        dl = sandbox.download_files(["/workspace/repo/probe.txt"])
        assert dl[0].content == b"pod-check-ok"

        # 3. Start sidecar on same isolated Pod network (127.0.0.1:8091) with ZERO host port binding!
        sidecar_profile = SidecarProfileSpec(
            name="pod-loopback-probe",
            description="Minimal HTTP sidecar proving 127.0.0.1 Pod sharing",
            services=[
                SidecarServiceSpec(
                    name="mock-tc",
                    image="python:3.12-slim",
                    command=["python3", "-m", "http.server", "8091", "--bind", "127.0.0.1"],
                    ports=[8091],
                )
            ],
        )
        started = runtime.start_sidecar_profile(handle, sidecar_profile)
        assert len(started) == 1
        time.sleep(1.5)

        probe = sandbox.execute(
            "python3 -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8091').status)\"",
            timeout=15,
        )
        assert probe.exit_code == 0, probe.output
        assert "200" in probe.output

        # 4. Suspend: sidecars removed & workspace container stopped (0 CPU/RAM)
        runtime.suspend(handle)
        client = runtime._get_client()
        ws_c = client.containers.get(handle.container_id)
        ws_c.reload()
        assert ws_c.status == "exited"
        assert handle.active_sidecars == []

        # 5. Warm Resume: workspace wakes up & retains written files!
        runtime.resume(handle)
        ws_c.reload()
        assert ws_c.status == "running"
        after_resume = sandbox.execute("cat /workspace/repo/probe.txt", timeout=15)
        assert after_resume.exit_code == 0
        assert "pod-check-ok" in after_resume.output
    finally:
        runtime.destroy(handle)
        client = runtime._get_client()
        with pytest.raises(docker.errors.NotFound):
            client.containers.get(handle.container_id)


@pytest.mark.asyncio
async def test_seata_go_composite_bug_pr_replay_full_api_sse_and_multitenant_isolation(tmp_path: Path) -> None:
    """Replay a realistic Seata-Go composite-bug PR through FastAPI -> Orchestrator -> Postgres -> SSE -> Webhook."""
    # Create a fast local clone of real incubator-seata-go with a synthetic buggy PR branch
    local_clone = tmp_path / "seata-go-pr-replay"
    subprocess.run(["git", "clone", "--depth", "1", str(LOCAL_SEATA_REPO), str(local_clone)], check=True, capture_output=True)
    git_env = {
        "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
        "GIT_AUTHOR_NAME": "AI Contributor",
        "GIT_AUTHOR_EMAIL": "ai@local.invalid",
        "GIT_COMMITTER_NAME": "AI Contributor",
        "GIT_COMMITTER_EMAIL": "ai@local.invalid",
    }
    subprocess.run(["git", "checkout", "-b", "pr-buggy-at-rollback"], cwd=str(local_clone), env=git_env, check=True)

    # Inject 3 real Seata-Go bug classes: Go 1.21 `slices`, `%w` wrapping SeataError breaking bare type assertion, and forbidden `changes/dev.md` edit
    target_go = local_clone / "pkg/datasource/sql/at_resource_manager.go"
    original_go = target_go.read_text(encoding="utf-8")
    patched_go = original_go.replace('"context"\n', '"context"\n\t"slices"\n', 1).replace(
        "transErr, ok := err.(*serr.SeataError)",
        'wrapped := fmt.Errorf("undo failed: %w", err)\n\t\ttransErr, ok := wrapped.(*serr.SeataError)',
        1,
    )
    target_go.write_text(patched_go, encoding="utf-8")
    changes_file = local_clone / "changes/dev.md"
    changes_file.write_text(changes_file.read_text(encoding="utf-8") + "\n- [#1301] wrap error\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(local_clone), env=git_env, check=True)
    subprocess.run(["git", "commit", "-m", "fix(sql): wrap rollback error"], cwd=str(local_clone), env=git_env, check=True)
    subprocess.run(["git", "checkout", "master"], cwd=str(local_clone), env=git_env, check=True)

    settings = Settings(
        database_url=PG_SQLALCHEMY_URI,
        langgraph_pg_uri=PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "workspaces",
        git_mirror_root_dir=tmp_path / "mirrors",
        github_webhook_secret="test-wh-secret",
        sub2api_api_key="",  # deterministic full pipeline mode
    )
    app = create_app(settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False)

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Health & Packs
            health = (await client.get("/api/health")).json()
            assert health["status"] == "ok"
            assert health["zero_trust_no_merge"] is True
            assert "seata-go" in health["packs_loaded"]

            # 2. Tenant A login
            login_a = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": f"owner-a-{uuid.uuid4().hex[:6]}", "seed_demo_data": False},
                )
            ).json()
            headers_a = {"Authorization": f"Bearer {login_a['access_token']}"}

            # 3. Register repo pointing to our real Seata-Go clone -> auto-matches `seata-go` pack!
            repo_resp = (
                await client.post(
                    "/api/repos",
                    headers=headers_a,
                    json={
                        "full_name": "apache/incubator-seata-go",
                        "clone_url": str(local_clone),
                    },
                )
            ).json()
            repo = repo_resp["repository"]
            assert repo["pack_id"] == "seata-go"

            # 4. Trigger full review on the buggy PR branch (no release-note in body!)
            rev_resp = await client.post(
                "/api/reviews",
                headers=headers_a,
                json={
                    "repository_id": repo["id"],
                    "pr_number": 1301,
                    "pr_title": "fix(sql): wrap rollback error",
                    "pr_body": "Improves error logs",
                    "pr_ref": "refs/heads/pr-buggy-at-rollback",
                    "run_sync": True,
                },
            )
            assert rev_resp.status_code == 201, rev_resp.text
            run_id = rev_resp.json()["review"]["id"]

            # 5. Inspect detailed review: MUST catch all 4 P0 bugs & suspend workspace automatically!
            detail = (await client.get(f"/api/reviews/{run_id}", headers=headers_a)).json()["review"]
            assert detail["status"] == "COMPLETED"
            assert detail["merge_verdict"] in {"NEEDS_AUTHOR_CHANGES", "ARCHITECTURE_HIGH_RISK"}
            assert detail["workspace"]["status"] == "SUSPENDED"
            assert detail["workspace"]["remaining_ttl_seconds"] > 47 * 3600
            rule_ids = {f["rule_id"] for f in detail["findings"]}
            assert "SEATA-NORM-001" in rule_ids  # frozen changes/dev.md
            assert "SEATA-NORM-002" in rule_ids  # missing bilingual release-note
            assert "SEATA-GO120-001" in rule_ids  # Go 1.21 `slices` import
            assert "SEATA-TX-010" in rule_ids  # `%w` wrapping SeataError
            assert len(detail["traces"]) >= 3

            # 6. Verify SSE stream emits persisted trace events cleanly
            sse_resp = await client.get(f"/api/reviews/{run_id}/stream", headers=headers_a)
            assert sse_resp.status_code == 200
            assert "event: completed" in sse_resp.text

            # 7. Publish selected findings + mark one as false positive (writes to Postgres /memories/AGENTS.md!)
            first_fid = detail["findings"][0]["id"]
            pub = (
                await client.post(
                    f"/api/reviews/{run_id}/publish",
                    headers=headers_a,
                    json={"finding_ids": [first_fid], "event": "COMMENT"},
                )
            ).json()
            assert pub["ok"] is True
            assert pub["merge_blocked"] is True

            fb = (
                await client.post(
                    f"/api/reviews/{run_id}/findings/{first_fid}/feedback",
                    headers=headers_a,
                    json={"status": "FALSE_POSITIVE", "note": "Test feedback"},
                )
            ).json()
            assert fb["memory_updated"] is True

            # 8. Multi-tenant isolation: Tenant B MUST get 404 on Tenant A's review!
            login_b = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": f"owner-b-{uuid.uuid4().hex[:6]}", "seed_demo_data": False},
                )
            ).json()
            headers_b = {"Authorization": f"Bearer {login_b['access_token']}"}
            forbidden_detail = await client.get(f"/api/reviews/{run_id}", headers=headers_b)
            assert forbidden_detail.status_code == 404

            # 9. GitHub Webhook `pull_request` closed+merged immediately destroys suspended workspace!
            wh_payload = json.dumps(
                {
                    "action": "closed",
                    "pull_request": {"number": 1301, "merged": True},
                    "repository": {"full_name": "apache/incubator-seata-go"},
                }
            ).encode("utf-8")
            sig = "sha256=" + hmac.new(b"test-wh-secret", wh_payload, hashlib.sha256).hexdigest()
            wh_resp = await client.post(
                "/api/webhooks/github",
                content=wh_payload,
                headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sig},
            )
            assert wh_resp.status_code == 200
            assert detail["workspace"]["id"] in wh_resp.json()["destroyed_workspace_ids"]
