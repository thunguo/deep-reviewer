"""v1.1 M1 tests: Private Repo zero-leak ephemeral Git auth, full GHES routing & OAuth URL derivation, and FORGE_CA_BUNDLE."""

from __future__ import annotations

import base64
import subprocess
from pathlib import Path

import httpx
import pytest
import respx
from deepreviewer_worker.workflows import StaggeredPRMergePoller
from reviewer_core.agent.ci_diagnoser import fetch_failing_actions_log_excerpts
from reviewer_core.forge import (
    build_httpx_ssl_verify,
    derive_forge_graphql_url,
    derive_forge_oauth_urls,
    derive_forge_web_base,
    is_live_forge_pr_url,
    normalize_github_api_base,
)
from reviewer_core.sandbox.git_worktree import (
    GitMirrorWorktreeManager,
    build_ephemeral_git_auth_args,
)
from reviewer_core.security import TokenCipher


def test_ephemeral_git_auth_header_never_persists_token_and_redacts_errors(tmp_path: Path) -> None:
    """Private HTTPS repos use ephemeral `-c http.extraHeader`, never write PAT to `.git/config`, and redact errors."""
    secret_pat = "ghp_superSecretPrivateToken123456"
    args = build_ephemeral_git_auth_args("https://github.com/acme/private-repo.git", secret_pat)
    assert len(args) == 2 and args[0] == "-c"
    expected_b64 = base64.b64encode(f"x-access-token:{secret_pat}".encode()).decode("ascii")
    assert args[1] == f"http.extraHeader=AUTHORIZATION: basic {expected_b64}"

    # Demo tokens and local filesystem paths must NOT get auth headers
    assert build_ephemeral_git_auth_args("https://github.com/acme/repo.git", "gho_demo_123") == []
    assert build_ephemeral_git_auth_args("/tmp/local-repo.git", secret_pat) == []

    # Prepare a real local git repo and mirror it through GitMirrorWorktreeManager -> zero token in .git/config
    src = tmp_path / "src-repo"
    src.mkdir()
    subprocess.run(["git", "-C", str(src), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(src), "config", "user.email", "a@b.c"], check=True)
    subprocess.run(["git", "-C", str(src), "config", "user.name", "A"], check=True)
    (src / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(src), "add", "."], check=True)
    subprocess.run(["git", "-C", str(src), "commit", "-q", "-m", "init"], check=True)

    mgr = GitMirrorWorktreeManager(tmp_path / "mirrors", tmp_path / "ws")
    mirror = mgr.ensure_mirror("acme/private", str(src), access_token=secret_pat)
    git_cfg = (mirror / "config").read_text(encoding="utf-8")
    assert secret_pat not in git_cfg
    assert "AUTHORIZATION" not in git_cfg

    # Verify CalledProcessError redacts ephemeral auth headers completely
    with pytest.raises(subprocess.CalledProcessError) as exc_info:
        mgr._run_git(
            ["rev-parse", "--verify", "nonexistent-ref-xyz"],
            cwd=mirror,
            auth_args=args,
        )
    cmd_str = " ".join(str(x) for x in exc_info.value.cmd)
    assert secret_pat not in cmd_str
    assert expected_b64 not in cmd_str
    assert "<REDACTED>" in cmd_str


def test_ghes_url_derivations_and_ca_bundle_validation(tmp_path: Path) -> None:
    """Verify GitHub.com and GHES REST, Web, GraphQL, OAuth, PR URL, and CA bundle helpers."""
    # GitHub.com defaults
    assert normalize_github_api_base(None) == "https://api.github.com"
    assert derive_forge_web_base(None) == "https://github.com"
    assert derive_forge_graphql_url(None) == "https://api.github.com/graphql"
    assert derive_forge_oauth_urls(None) == (
        "https://github.com/login/oauth/authorize",
        "https://github.com/login/oauth/access_token",
    )

    # GHES host normalization
    ghes = "https://git.corp.internal"
    assert normalize_github_api_base(ghes) == "https://git.corp.internal/api/v3"
    assert derive_forge_web_base(ghes) == "https://git.corp.internal"
    assert derive_forge_graphql_url(ghes) == "https://git.corp.internal/api/graphql"
    assert derive_forge_oauth_urls(ghes) == (
        "https://git.corp.internal/login/oauth/authorize",
        "https://git.corp.internal/login/oauth/access_token",
    )

    assert is_live_forge_pr_url("https://git.corp.internal/org/repo/pull/9", api_base_url=ghes) is True
    assert is_live_forge_pr_url("https://github.com/org/repo/pull/9", api_base_url=ghes) is True
    assert is_live_forge_pr_url("", api_base_url=ghes) is False

    # CA bundle validation
    assert build_httpx_ssl_verify("") is True
    with pytest.raises(FileNotFoundError):
        build_httpx_ssl_verify(str(tmp_path / "missing-ca.pem"))


@pytest.mark.asyncio
async def test_ghes_poller_and_ci_log_fetcher_route_to_custom_api_base() -> None:
    """StaggeredPRMergePoller and CI Actions log fetcher target GHES `/api/v3` instead of hardcoding api.github.com."""
    ghes_api = "https://git.corp.internal/api/v3"
    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{ghes_api}/repos/corp/app/pulls/12").mock(
            return_value=httpx.Response(
                200,
                json={"number": 12, "state": "closed", "merged": True},
                headers={"ETag": '"ghes-etag-1"', "X-RateLimit-Remaining": "4999"},
            )
        )
        mock.get(f"{ghes_api}/repos/corp/app/actions/jobs/7788/logs").mock(
            return_value=httpx.Response(200, text="line1\n--- FAIL: TestAuth (0.01s)\npanic: boom\n")
        )

        poller = StaggeredPRMergePoller(cipher=TokenCipher("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="))
        status_kind, payload, remaining = await poller._fetch_pr_state(
            owner="corp",
            repo="app",
            pr_number=12,
            access_token="ghp_corp_token",
            api_base=ghes_api,
        )
        assert status_kind == "ok"
        assert payload is not None and payload["merged"] is True
        assert remaining == 4999

        logs = await fetch_failing_actions_log_excerpts(
            "corp",
            "app",
            [{"name": "unit-tests", "html_url": "https://git.corp.internal/corp/app/actions/runs/1/job/7788"}],
            access_token="ghp_corp_token",
            api_base=ghes_api,
        )
        assert "unit-tests" in logs
        assert "TestAuth" in logs["unit-tests"]
