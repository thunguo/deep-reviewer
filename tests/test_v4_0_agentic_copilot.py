"""DeepReviewer v4.0 Slice 2 tests: Agentic Multi-Turn Codebase-Grounded Streaming Copilot."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from langchain_core.messages import AIMessage
from reviewer_core.agent.copilot_agent import (
    CopilotAgentService,
    CopilotWorktreeToolkit,
    validate_sandbox_verify_command,
)
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    DatabaseManager,
    PullRequestRecord,
    Repository,
    User,
    Workspace,
    WorkspaceStatus,
)

PG_URL = os.getenv(
    "DEEPREVIEWER_TEST_PG_URL",
    "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer",
)


def test_sandbox_verify_command_allowlist_security() -> None:
    assert validate_sandbox_verify_command("pytest tests/test_auth.py -q")[0] is True
    assert validate_sandbox_verify_command("go test ./pkg/auth/...")[0] is True
    assert validate_sandbox_verify_command("npm run typecheck")[0] is True

    # Injection & destructive commands MUST be blocked
    for bad_cmd in (
        "pytest; rm -rf /",
        "go test ./... && curl http://evil.example",
        "pytest | cat /etc/passwd",
        "rm -rf /workspace",
        "git push origin main",
        "python -c 'import os; os.system(\"id\")'",
        "bash -c 'echo pwned'",
    ):
        ok, _ = validate_sandbox_verify_command(bad_cmd)
        assert ok is False, f"Expected command to be blocked: {bad_cmd}"


def test_worktree_toolkit_path_confinement_and_reads(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "auth.py").write_text(
        "def verify_token(tok: str) -> bool:\n    return tok.startswith('drv_')\n",
        encoding="utf-8",
    )
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\n", encoding="utf-8")

    tk = CopilotWorktreeToolkit(worktree_path=tmp_path, raw_diff="", allow_sandbox=False)

    st, text = tk.read_repo_file("pkg/auth.py", 1, 20)
    assert st == "ok"
    assert "verify_token" in text

    st_trav, _ = tk.read_repo_file("../../etc/passwd")
    assert st_trav == "blocked"

    st_git, _ = tk.read_repo_file(".git/config")
    assert st_git == "blocked"

    st_grep, grep_out = tk.grep_repo_symbol("verify_token")
    assert st_grep == "ok"
    assert "pkg/auth.py" in grep_out


class _ToolCallingStubLLM:
    """Stub LLM that invokes `read_repo_file` on turn 1 and synthesizes grounded reply on turn 2."""

    def __init__(self) -> None:
        self.calls = 0

    def bind_tools(self, _tools: Any) -> _ToolCallingStubLLM:
        return self

    async def ainvoke(self, messages: list[Any]) -> AIMessage:
        self.calls += 1
        if self.calls == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_read_1",
                        "name": "read_repo_file",
                        "args": {"path": "pkg/auth.py", "start_line": 1, "end_line": 10},
                    }
                ],
            )
        # Verify the tool result actually reached the model
        tool_contents = [str(getattr(m, "content", "")) for m in messages if m.type == "tool"]
        assert any("verify_token" in c for c in tool_contents)
        return AIMessage(
            content="Verified `pkg/auth.py:L1`: `verify_token` checks the `drv_` prefix cleanly."
        )


@pytest.mark.asyncio
async def test_agentic_copilot_tool_loop_reads_real_worktree(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "auth.py").write_text(
        "def verify_token(tok: str) -> bool:\n    return tok.startswith('drv_')\n",
        encoding="utf-8",
    )
    tk = CopilotWorktreeToolkit(worktree_path=tmp_path, raw_diff="", allow_sandbox=False)
    agent = CopilotAgentService()

    events: list[tuple[str, dict[str, Any]]] = []
    async for ev in agent.stream_turn(
        question="Does verify_token validate the prefix?",
        repo_full_name="acme/demo",
        pr_number=42,
        pr_title="Auth prefix check",
        pack_name="Generic",
        asker_login="reviewer",
        response_language="en",
        history_messages=[],
        findings=[],
        ci_summary={},
        timeline={},
        raw_diff="",
        context_finding_ids=[],
        context_files=["pkg/auth.py"],
        context_ci_checks=[],
        toolkit=tk,
        llm=_ToolCallingStubLLM(),
        model_name="stub-gpt",
    ):
        events.append(ev)

    names = [n for n, _ in events]
    assert "copilot_meta" in names
    assert "tool_start" in names
    assert "tool_end" in names
    assert "token" in names
    assert names[-1] == "done"
    done_data = events[-1][1]
    assert "verify_token" in done_data["answer_markdown"]
    assert len(done_data["tool_calls"]) == 1
    assert done_data["tool_calls"][0]["tool"] == "read_repo_file"
    assert done_data["tool_calls"][0]["status"] == "ok"


@pytest.mark.asyncio
async def test_copilot_sse_stream_and_multi_turn_persistence_api(tmp_path: Path) -> None:
    wt_dir = tmp_path / "pr_wt"
    (wt_dir / "src").mkdir(parents=True)
    (wt_dir / "src" / "service.py").write_text(
        "def compute_total(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )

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
                json={"github_login": "v4_copilot_admin", "role": "admin", "seed_demo_data": False},
            )
            assert login.status_code == 200
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            db = DatabaseManager(PG_URL)
            try:
                async with db.session() as sess:
                    user = (
                        await sess.execute(
                            User.__table__.select().where(User.github_login == "v4_copilot_admin")
                        )
                    ).first()
                    assert user is not None
                    uid = user.id
                    ts = int(datetime.now(UTC).timestamp())
                    repo = Repository(
                        tenant_id=uid,
                        owner="v4cop",
                        name=f"coprepo-{ts}",
                        full_name=f"v4cop/coprepo-{ts}",
                        default_branch="main",
                        pack_id="generic",
                        is_community_shared=True,
                    )
                    sess.add(repo)
                    await sess.flush()
                    pr = PullRequestRecord(
                        repository_id=repo.id,
                        pr_number=77,
                        title="Service math update",
                        author_login="v4_copilot_admin",
                        state="open",
                        head_sha="cccc3333",
                        base_branch="main",
                    )
                    sess.add(pr)
                    ws = Workspace(
                        tenant_id=uid,
                        repository_id=repo.id,
                        pr_number=77,
                        status=WorkspaceStatus.SUSPENDED.value,
                        worktree_path=str(wt_dir),
                    )
                    sess.add(ws)
                    await sess.flush()
                    pr_id = pr.id

                # 1. Stream ask with focused file from warm suspended worktree
                stream_resp = await client.post(
                    f"/api/prs/{pr_id}/ask/stream",
                    headers=headers,
                    json={
                        "question": "Inspect src/service.py and explain compute_total.",
                        "response_language": "en",
                        "context_files": ["src/service.py"],
                    },
                )
                assert stream_resp.status_code == 200
                assert "text/event-stream" in stream_resp.headers.get("content-type", "")
                raw_sse = stream_resp.text
                assert "event: copilot_meta" in raw_sse
                assert "event: tool_start" in raw_sse
                assert "event: tool_end" in raw_sse
                assert "event: token" in raw_sse
                assert "event: done" in raw_sse
                assert "compute_total" in raw_sse

                # 2. Verify persisted messages via GET /copilot/messages
                list_resp = await client.get(f"/api/prs/{pr_id}/copilot/messages", headers=headers)
                assert list_resp.status_code == 200
                data = list_resp.json()
                assert data["worktree_available"] is True
                assert len(data["messages"]) == 2
                assert data["messages"][0]["role"] == "user"
                assert data["messages"][1]["role"] == "assistant"
                assert len(data["messages"][1]["tool_calls"]) >= 1
                assert json.dumps(data["messages"][1]["tool_calls"]).find("read_repo_file") != -1

                # 3. Clear thread soft-archives messages
                del_resp = await client.delete(f"/api/prs/{pr_id}/copilot/messages", headers=headers)
                assert del_resp.status_code == 200
                assert del_resp.json()["archived_count"] == 2

                after_clear = await client.get(f"/api/prs/{pr_id}/copilot/messages", headers=headers)
                assert after_clear.status_code == 200
                assert after_clear.json()["messages"] == []
            finally:
                await db.close()
