"""DeepReviewer v1.9 M3 tests: Alembic 0007, GitLab OAuth2, Generic OIDC SSO (real RSA-2048 JWKS), and anti-takeover isolation."""

from __future__ import annotations

import json
import urllib.parse
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import psycopg
import pytest
import respx
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from cryptography.hazmat.primitives.asymmetric import rsa
from deepreviewer_api.main import create_app
from jwt.algorithms import RSAAlgorithm
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    AuditLog,
    DatabaseManager,
    GitHubCredential,
    Repository,
    User,
    UserRole,
)
from reviewer_core.persistence.safe_migrate import resolve_alembic_ini, run_safe_migrate
from reviewer_core.security.oidc import OAUTH_STATE_COOKIE_NAME
from sqlalchemy import select

PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_SSO = "deepreviewer_v19_sso_test"
SA_SSO = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_SSO}"


def _reset_db(name: str = DB_SSO) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


def _make_rsa_keypair() -> tuple[rsa.RSAPrivateKey, dict[str, object]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    pub_jwk["kid"] = "v19-test-rsa-key-1"
    pub_jwk["use"] = "sig"
    pub_jwk["alg"] = "RS256"
    return private_key, {"keys": [pub_jwk]}


def test_alembic_0007_upgrade_and_downgrade_roundtrip() -> None:
    _reset_db()
    res = run_safe_migrate(SA_SSO, target_revision="0007_v1_9_sso_identities")
    assert res.current_revision == "0007_v1_9_sso_identities"

    ini_path = resolve_alembic_ini()
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", SA_SSO)
    command.downgrade(cfg, "0006_v1_8_checks_yaml")

    res_up = run_safe_migrate(SA_SSO, target_revision="0007_v1_9_sso_identities")
    assert res_up.previous_revision == "0006_v1_8_checks_yaml"
    assert res_up.current_revision == "0007_v1_9_sso_identities"


@pytest.mark.asyncio
async def test_gitlab_oauth2_and_generic_oidc_sso_e2e_with_real_rsa_jwks() -> None:
    _reset_db()
    run_safe_migrate(SA_SSO, target_revision="head")

    private_key, jwks_doc = _make_rsa_keypair()
    issuer = "https://idp.corp.example"

    settings = Settings(
        database_url=SA_SSO,
        app_secret_key="v19-sso-test-secret-key-at-least-32-bytes",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
        web_base_url="http://localhost:3000",
        gitlab_oauth_client_id="gl-client-id",
        gitlab_oauth_client_secret="gl-client-secret",
        gitlab_oauth_base_url="https://gitlab.corp.example",
        gitlab_oauth_redirect_uri="http://testserver/api/auth/gitlab/callback",
        oidc_issuer_url=issuer,
        oidc_client_id="oidc-client-id",
        oidc_client_secret="oidc-client-secret",
        oidc_redirect_uri="http://testserver/api/auth/oidc/callback",
        oidc_display_name="Corp Okta SSO",
        oidc_admin_groups="platform-admins",
        oidc_maintainer_groups="eng-maintainers",
    )
    app = create_app(settings=settings)

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        async with db.session() as session:
            # Pre-seed an existing GitHub user named `alice` to verify anti-takeover isolation!
            gh_alice = User(
                id="u-gh-alice",
                github_id=10001,
                github_login="alice",
                auth_provider="github",
                role=UserRole.ADMIN.value,
            )
            session.add(gh_alice)
            await session.flush()
            gl_repo = Repository(
                id="repo-gl-sso",
                tenant_id=gh_alice.id,
                owner="acme",
                name="payments",
                full_name="acme/payments",
                default_branch="main",
                forge_type="gitlab",
                forge_api_base_url="https://gitlab.corp.example/api/v4",
            )
            session.add(gl_repo)
            await session.flush()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", follow_redirects=False
        ) as client:
            # 1. `/api/auth/config` advertises both GitLab OAuth2 and Generic OIDC
            cfg_resp = await client.get("/api/auth/config")
            assert cfg_resp.status_code == 200
            cfg_json = cfg_resp.json()
            assert cfg_json["gitlab_oauth_enabled"] is True
            assert cfg_json["oidc_enabled"] is True
            assert cfg_json["oidc_display_name"] == "Corp Okta SSO"

            # 2. GitLab OAuth2 login redirect sets signed state cookie + PKCE challenge
            gl_login = await client.get("/api/auth/gitlab/login")
            assert gl_login.status_code == 307
            gl_loc = gl_login.headers["location"]
            parsed_gl = urllib.parse.urlparse(gl_loc)
            gl_qs = urllib.parse.parse_qs(parsed_gl.query)
            gl_state = gl_qs["state"][0]
            assert gl_qs["code_challenge_method"] == ["S256"]
            assert OAUTH_STATE_COOKIE_NAME in gl_login.cookies

            # Bad CSRF state MUST be rejected with 400
            bad_state_resp = await client.get(
                "/api/auth/gitlab/callback",
                params={"code": "abc", "state": "wrong-state"},
            )
            assert bad_state_resp.status_code == 400

            # Valid GitLab OAuth2 callback as username `alice` -> must NOT hijack GitHub `alice`, gets `alice-gitlab`, syncs GitLab maintainer permission!
            with respx.mock(assert_all_called=False) as mock:
                mock.post("https://gitlab.corp.example/oauth/token").mock(
                    return_value=httpx.Response(200, json={"access_token": "gl-oauth-tok-1"})
                )
                mock.get("https://gitlab.corp.example/api/v4/user").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "id": 9001,
                            "username": "alice",
                            "name": "Alice GitLab",
                            "email": "alice@gitlab.corp",
                        },
                    )
                )
                mock.get("https://gitlab.corp.example/api/v4/projects/acme%2Fpayments").mock(
                    return_value=httpx.Response(
                        200,
                        json={"permissions": {"project_access": {"access_level": 40}}},
                    )
                )
                gl_cb = await client.get(
                    "/api/auth/gitlab/callback",
                    params={"code": "valid-gl-code", "state": gl_state},
                )
            assert gl_cb.status_code == 307, gl_cb.text
            assert "dr_session" in gl_cb.cookies

            # 3. Generic OIDC SSO login + real RS256 signed ID token verification
            with respx.mock(assert_all_called=False) as mock:
                mock.get(f"{issuer}/.well-known/openid-configuration").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "issuer": issuer,
                            "authorization_endpoint": f"{issuer}/authorize",
                            "token_endpoint": f"{issuer}/token",
                            "jwks_uri": f"{issuer}/jwks.json",
                        },
                    )
                )
                oidc_login = await client.get("/api/auth/oidc/login")
            assert oidc_login.status_code == 307
            oidc_qs = urllib.parse.parse_qs(urllib.parse.urlparse(oidc_login.headers["location"]).query)
            oidc_state = oidc_qs["state"][0]
            oidc_nonce = oidc_qs["nonce"][0]

            now = datetime.now(UTC)
            valid_id_token = jwt.encode(
                {
                    "iss": issuer,
                    "sub": "okta-user-42",
                    "aud": "oidc-client-id",
                    "nonce": oidc_nonce,
                    "preferred_username": "bob.sre",
                    "name": "Bob SRE",
                    "email": "bob@corp.example",
                    "groups": ["eng-maintainers"],
                    "iat": int(now.timestamp()),
                    "exp": int((now + timedelta(minutes=10)).timestamp()),
                },
                private_key,
                algorithm="RS256",
                headers={"kid": "v19-test-rsa-key-1"},
            )
            tampered_nonce_token = jwt.encode(
                {
                    "iss": issuer,
                    "sub": "okta-user-42",
                    "aud": "oidc-client-id",
                    "nonce": "wrong-nonce",
                    "iat": int(now.timestamp()),
                    "exp": int((now + timedelta(minutes=10)).timestamp()),
                },
                private_key,
                algorithm="RS256",
                headers={"kid": "v19-test-rsa-key-1"},
            )

            # Tampered nonce MUST be rejected with 401
            with respx.mock(assert_all_called=False) as mock:
                mock.get(f"{issuer}/.well-known/openid-configuration").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "issuer": issuer,
                            "authorization_endpoint": f"{issuer}/authorize",
                            "token_endpoint": f"{issuer}/token",
                            "jwks_uri": f"{issuer}/jwks.json",
                        },
                    )
                )
                mock.post(f"{issuer}/token").mock(
                    return_value=httpx.Response(200, json={"id_token": tampered_nonce_token})
                )
                mock.get(f"{issuer}/jwks.json").mock(
                    return_value=httpx.Response(200, json=jwks_doc)
                )
                bad_oidc = await client.get(
                    "/api/auth/oidc/callback",
                    params={"code": "oidc-code", "state": oidc_state},
                )
            assert bad_oidc.status_code == 401

            # Valid RS256 ID token succeeds and maps `eng-maintainers` -> `maintainer`
            with respx.mock(assert_all_called=False) as mock:
                mock.get(f"{issuer}/.well-known/openid-configuration").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "issuer": issuer,
                            "authorization_endpoint": f"{issuer}/authorize",
                            "token_endpoint": f"{issuer}/token",
                            "jwks_uri": f"{issuer}/jwks.json",
                        },
                    )
                )
                mock.post(f"{issuer}/token").mock(
                    return_value=httpx.Response(200, json={"id_token": valid_id_token})
                )
                mock.get(f"{issuer}/jwks.json").mock(
                    return_value=httpx.Response(200, json=jwks_doc)
                )
                ok_oidc = await client.get(
                    "/api/auth/oidc/callback",
                    params={"code": "oidc-code", "state": oidc_state},
                )
            assert ok_oidc.status_code == 307, ok_oidc.text
            assert "dr_session" in ok_oidc.cookies

        # 4. Verify DB records: anti-takeover, GitLab token & perms, OIDC group role, AuditLog
        async with db.session() as session:
            orig_alice = await session.get(User, "u-gh-alice")
            assert orig_alice is not None and orig_alice.auth_provider == "github"

            gl_user = (
                await session.execute(
                    select(User).where(
                        User.external_subject == "gitlab:https://gitlab.corp.example:9001"
                    )
                )
            ).scalar_one()
            assert gl_user.github_login == "alice-gitlab"
            assert gl_user.github_id < 0
            assert gl_user.role == UserRole.MAINTAINER.value
            assert gl_user.github_repo_permissions_json["acme/payments"] == "maintain"
            gl_cred = (
                await session.execute(
                    select(GitHubCredential).where(GitHubCredential.user_id == gl_user.id)
                )
            ).scalar_one()
            assert gl_cred.encrypted_gitlab_pat_token is not None

            oidc_user = (
                await session.execute(
                    select(User).where(User.external_subject == f"oidc:{issuer}:okta-user-42")
                )
            ).scalar_one()
            assert oidc_user.github_login == "bob.sre"
            assert oidc_user.role == UserRole.MAINTAINER.value

            sso_audits = list(
                (await session.execute(select(AuditLog).where(AuditLog.action == "auth.sso_login")))
                .scalars()
                .all()
            )
            assert len(sso_audits) == 2
