"""Adversarial Zero-Trust No-Merge transport tests, AES-256-GCM encryption, and sandbox env sanitization."""

from __future__ import annotations

import httpx
import pytest
from cryptography.exceptions import InvalidTag
from reviewer_core.github_gateway import (
    GitHubGateway,
    MergeOperationForbiddenError,
    NoMergeGuardTransport,
    assert_git_push_allowed,
)
from reviewer_core.sandbox import sanitize_sandbox_env
from reviewer_core.security import TokenCipher


def _ok_mock_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "path": request.url.path})

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_no_merge_transport_blocks_rest_pr_merge() -> None:
    async with GitHubGateway("gho_test_token", transport=_ok_mock_transport()) as gw:
        with pytest.raises(MergeOperationForbiddenError):
            await gw.raw_request("PUT", "/repos/apache/incubator-seata-go/pulls/1299/merge", json={"merge_method": "squash"})


@pytest.mark.asyncio
async def test_no_merge_transport_blocks_branch_merge_and_protected_refs() -> None:
    async with GitHubGateway("gho_test_token", transport=_ok_mock_transport()) as gw:
        with pytest.raises(MergeOperationForbiddenError):
            await gw.raw_request("POST", "/repos/apache/incubator-seata-go/merges", json={"base": "master", "head": "pr-1"})

        with pytest.raises(MergeOperationForbiddenError):
            await gw.raw_request("PATCH", "/repos/apache/incubator-seata-go/git/refs/heads/master", json={"sha": "abc"})

        with pytest.raises(MergeOperationForbiddenError):
            await gw.raw_request("DELETE", "/repos/apache/incubator-seata-go/git/refs/heads/2.2")

        with pytest.raises(MergeOperationForbiddenError):
            await gw.raw_request(
                "PUT",
                "/repos/apache/incubator-seata-go/contents/README.md",
                json={"message": "direct commit", "content": "YQ==", "branch": "master"},
            )


@pytest.mark.asyncio
async def test_no_merge_transport_blocks_graphql_merge_mutations_even_with_comments() -> None:
    async with GitHubGateway("gho_test_token", transport=_ok_mock_transport()) as gw:
        with pytest.raises(MergeOperationForbiddenError):
            await gw.raw_request(
                "POST",
                "/graphql",
                json={"query": "mutation { # bypass attempt\n  mergePullRequest(input: {pullRequestId: \"1\"}) { clientMutationId } }"},
            )

        with pytest.raises(MergeOperationForbiddenError):
            await gw.raw_request(
                "POST",
                "/graphql",
                json={"query": "mutation { enablePullRequestAutoMerge(input: {pullRequestId: \"1\"}) { clientMutationId } }"},
            )


@pytest.mark.asyncio
async def test_no_merge_transport_allows_reads_and_review_comments() -> None:
    guard = NoMergeGuardTransport(wrapped=_ok_mock_transport())
    async with httpx.AsyncClient(base_url="https://api.github.com", transport=guard) as client:
        r1 = await client.get("/repos/apache/incubator-seata-go/pulls/1299")
        assert r1.status_code == 200
        r2 = await client.post("/repos/apache/incubator-seata-go/pulls/1299/reviews", json={"event": "COMMENT", "body": "ok"})
        assert r2.status_code == 200
        r3 = await client.post("/repos/apache/incubator-seata-go/issues/1299/comments", json={"body": "git apply patch"})
        assert r3.status_code == 200


def test_git_push_protected_branch_guard() -> None:
    with pytest.raises(MergeOperationForbiddenError):
        assert_git_push_allowed("refs/heads/master")
    with pytest.raises(MergeOperationForbiddenError):
        assert_git_push_allowed("main")
    with pytest.raises(MergeOperationForbiddenError):
        assert_git_push_allowed("2.2")
    assert_git_push_allowed("refs/heads/fix/at-rollback")


def test_token_cipher_aes256_gcm_roundtrip_and_aad_isolation() -> None:
    cipher = TokenCipher("test-master-key-material-32bytes!!")
    c1 = cipher.encrypt("gho_super_secret_token", associated_data="tenant-a")
    c2 = cipher.encrypt("gho_super_secret_token", associated_data="tenant-a")
    assert c1 != c2  # unique 96-bit nonce per encryption
    assert cipher.decrypt(c1, associated_data="tenant-a") == "gho_super_secret_token"

    # Wrong tenant AAD must fail authentication
    with pytest.raises(InvalidTag):
        cipher.decrypt(c1, associated_data="tenant-b")


def test_sandbox_env_strips_all_credentials() -> None:
    env = sanitize_sandbox_env(
        {
            "GO_PRIMARY_BIN": "/usr/local/go1.20/bin/go",
            "GITHUB_TOKEN": "gho_leak",
            "SUB2API_API_KEY": "sk-leak",
            "DATABASE_URL": "postgresql://secret",
            "OAUTH_SECRET": "top-secret",
        }
    )
    assert env["GO_PRIMARY_BIN"] == "/usr/local/go1.20/bin/go"
    for forbidden in ("GITHUB_TOKEN", "SUB2API_API_KEY", "DATABASE_URL", "OAUTH_SECRET"):
        assert forbidden not in env
