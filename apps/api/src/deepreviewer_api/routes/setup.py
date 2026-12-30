"""Dual-mode instance setup (60s Solo Quickstart + Community upgrade), Solo password login, and LLM preset/probe APIs."""

from __future__ import annotations

import logging
import time
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from reviewer_core.agent import (
    get_provider_preset,
    resolve_tier_models,
    serialize_provider_presets,
)
from reviewer_core.config import Settings
from reviewer_core.forge import (
    GitHubForgeProvider,
    GitLabForgeProvider,
    derive_forge_web_base,
    derive_gitlab_web_base,
    normalize_github_api_base,
    normalize_gitlab_api_base,
)
from reviewer_core.github_gateway import NoMergeGuardTransport, fetch_public_or_authed_open_pulls
from reviewer_core.persistence import (
    GitHubCredential,
    InstanceConfig,
    PullRequestRecord,
    Repository,
    TenantSetting,
    User,
    UserRole,
)
from reviewer_core.security import (
    create_session_token,
    generate_setup_token,
    hash_secret,
    synthesize_external_github_id,
    verify_secret,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    get_container,
    get_db_session,
    is_https_web_origin,
    require_admin,
)
from deepreviewer_api.rate_limit import (
    AUTH_RATE_LIMITER,
    enforce_llm_rate_limit,
    extract_client_ip,
)
from deepreviewer_api.schemas.api import (
    LLMTestRequest,
    SoloLoginRequest,
    SoloSetupInitRequest,
    UpgradeDeploymentModeRequest,
)
from reviewer_core import __version__ as DEEPRV_VERSION

router = APIRouter(prefix="/api", tags=["setup-and-llm"])
logger = logging.getLogger(__name__)


async def ensure_instance_config(
    session: AsyncSession,
    settings: Settings,
) -> tuple[InstanceConfig, str | None]:
    """Ensure singleton `InstanceConfig(id='default')` exists; returns `(config, newly_generated_setup_token)`."""
    cfg = await session.get(InstanceConfig, "default")
    if cfg is not None:
        # Respect explicit INITIAL_SETUP_TOKEN env override when onboarding is not yet completed
        env_token = settings.initial_setup_token.strip()
        if not cfg.onboarding_completed and cfg.deployment_mode == "solo":
            if env_token:
                if not verify_secret(env_token, cfg.setup_token_hash):
                    cfg.setup_token_hash = hash_secret(env_token)
                    await session.flush()
                return cfg, None
            if not cfg.setup_token_hash:
                raw_token = generate_setup_token()
                cfg.setup_token_hash = hash_secret(raw_token)
                await session.flush()
                return cfg, raw_token
        return cfg, None

    user_count = int((await session.execute(select(func.count()).select_from(User))).scalar_one() or 0)
    repo_count = int(
        (await session.execute(select(func.count()).select_from(Repository))).scalar_one() or 0
    )
    oauth_configured = settings.has_any_oauth_provider
    is_existing_community = (user_count > 0) or (repo_count > 0) or oauth_configured

    generated_token: str | None = None
    setup_token_hash: str | None = None
    if not is_existing_community:
        raw_token = settings.initial_setup_token.strip() or generate_setup_token()
        setup_token_hash = hash_secret(raw_token)
        if not settings.initial_setup_token.strip():
            generated_token = raw_token

    cfg = InstanceConfig(
        id="default",
        deployment_mode="community" if is_existing_community else "solo",
        onboarding_completed=is_existing_community,
        setup_token_hash=setup_token_hash,
        llm_provider_preset=settings.llm_provider_preset,
        llm_base_url=settings.llm_base_url,
        llm_tier=settings.llm_tier,
        daily_budget_usd=settings.daily_budget_usd,
        monthly_budget_usd=settings.monthly_budget_usd,
        budget_alert_ratio=settings.budget_alert_ratio,
        contributor_daily_review_limit=settings.contributor_daily_review_limit,
        default_ui_language=settings.default_ui_language,
    )
    session.add(cfg)
    await session.flush()
    return cfg, generated_token


@router.get("/setup/status")
async def get_setup_status(
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Public bootstrap status (never exposes secrets)."""
    inst, _ = await ensure_instance_config(session, container.settings)
    repo_count = int(
        (await session.execute(select(func.count()).select_from(Repository))).scalar_one() or 0
    )
    has_llm = bool(
        inst.encrypted_llm_api_key
        or container.settings.has_live_llm_key
        or inst.llm_provider_preset == "ollama"
    )
    return {
        "deployment_mode": inst.deployment_mode,
        "onboarding_completed": inst.onboarding_completed,
        "requires_setup_token": not inst.onboarding_completed and bool(inst.setup_token_hash),
        "github_oauth_configured": bool(container.settings.github_oauth_client_id.strip()),
        "gitlab_oauth_configured": container.settings.gitlab_oauth_enabled,
        "oidc_configured": container.settings.oidc_enabled,
        "enable_dev_auth": bool(container.settings.enable_dev_auth),
        "has_llm_key": has_llm,
        "has_repo": repo_count > 0,
        "default_ui_language": inst.default_ui_language,
        "version": DEEPRV_VERSION,
    }


@router.post("/setup/solo/init")
async def initialize_solo_instance(
    req: SoloSetupInitRequest,
    request: Request,
    response: Response,
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """60-second Solo Mode onboarding: verify setup token + GitHub PAT + save password & LLM preset."""
    client_ip = extract_client_ip(request)
    rate_key = f"solo_init:{client_ip}"
    allowed, retry_after = AUTH_RATE_LIMITER.check_allowed(rate_key)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many invalid setup token attempts. Retry after {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )

    inst, _ = await ensure_instance_config(session, container.settings)
    if inst.onboarding_completed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Instance has already completed initial onboarding.",
        )

    if inst.setup_token_hash and not verify_secret(req.setup_token.strip(), inst.setup_token_hash):
        AUTH_RATE_LIMITER.record_failure(rate_key)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid setup token. Check the DeepReviewer API startup logs or INITIAL_SETUP_TOKEN.",
        )
    AUTH_RATE_LIMITER.record_success(rate_key)

    raw_pat = req.github_pat.strip()
    is_gitlab_solo = req.forge_type == "gitlab"
    preset = get_provider_preset(req.llm_provider_preset)
    if preset.requires_api_key and not req.llm_api_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Provider `{preset.name}` requires an API key.",
        )

    gl_api_base = normalize_gitlab_api_base(req.forge_api_base_url) if is_gitlab_solo else ""
    if is_gitlab_solo:
        try:
            async with GitLabForgeProvider(
                raw_pat,
                api_base_url=gl_api_base,
                ca_bundle=container.settings.forge_ca_bundle or None,
            ) as gl_forge:
                gl_user = await gl_forge.get_authenticated_user()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 401:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="GitLab Personal Access Token is invalid or expired.",
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to verify GitLab PAT: HTTP {exc.response.status_code}",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to connect to GitLab API: {exc}",
            ) from exc

        gl_uid = str(gl_user.get("id") or "")
        login = str(gl_user.get("login") or gl_user.get("username") or "gitlab-owner").strip()
        ext_sub = f"gitlab:{gl_api_base.rstrip('/')}:{gl_uid or login}"
        user = (
            await session.execute(select(User).where(User.external_subject == ext_sub))
        ).scalar_one_or_none()
        if user is None:
            user = User(
                github_id=synthesize_external_github_id(ext_sub),
                github_login=login,
                auth_provider="gitlab",
                external_subject=ext_sub,
                name=gl_user.get("name") or login,
                email=gl_user.get("email"),
                avatar_url=gl_user.get("avatar_url"),
                role=UserRole.ADMIN.value,
                is_local_solo_owner=True,
                ui_language=req.default_ui_language,
            )
            session.add(user)
            await session.flush()
        else:
            user.role = UserRole.ADMIN.value
            user.is_local_solo_owner = True
            user.ui_language = req.default_ui_language

        enc_gl_pat = container.cipher.encrypt(raw_pat, associated_data=f"gitlab:{user.id}")
        enc_placeholder = container.cipher.encrypt(
            f"gho_demo_gitlab_{user.id}", associated_data=user.id
        )
        cred = (
            await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
        ).scalar_one_or_none()
        if cred is None:
            session.add(
                GitHubCredential(
                    user_id=user.id,
                    encrypted_access_token=enc_placeholder,
                    encrypted_gitlab_pat_token=enc_gl_pat,
                    gitlab_base_url=gl_api_base,
                    scopes="api",
                )
            )
        else:
            cred.encrypted_gitlab_pat_token = enc_gl_pat
            cred.gitlab_base_url = gl_api_base
    else:
        # Verify PAT against GitHub (or GHES) using NoMergeGuardTransport
        try:
            async with GitHubForgeProvider(raw_pat, api_base_url=req.forge_api_base_url) as forge:
                gh_user = await forge.get_authenticated_user()
                pat_scopes = ""
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 401:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="GitHub PAT is invalid or expired.",
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to verify GitHub PAT: HTTP {exc.response.status_code}",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to connect to GitHub API: {exc}",
            ) from exc

        github_id = int(gh_user["id"])
        login = str(gh_user["login"])

        user = (
            await session.execute(select(User).where(User.github_id == github_id))
        ).scalar_one_or_none()
        if user is None:
            user = User(
                github_id=github_id,
                github_login=login,
                name=gh_user.get("name") or login,
                email=gh_user.get("email"),
                avatar_url=gh_user.get("avatar_url"),
                role=UserRole.ADMIN.value,
                is_local_solo_owner=True,
                ui_language=req.default_ui_language,
            )
            session.add(user)
            await session.flush()
        else:
            user.role = UserRole.ADMIN.value
            user.is_local_solo_owner = True
            user.ui_language = req.default_ui_language

        enc_pat = container.cipher.encrypt(raw_pat, associated_data=user.id)
        cred = (
            await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
        ).scalar_one_or_none()
        if cred is None:
            session.add(
                GitHubCredential(
                    user_id=user.id,
                    encrypted_access_token=enc_pat,
                    encrypted_pat_token=enc_pat,
                    scopes=pat_scopes or "repo,read:user,workflow",
                    pat_scopes=pat_scopes or "repo,read:user,workflow",
                )
            )
        else:
            cred.encrypted_access_token = enc_pat
            cred.encrypted_pat_token = enc_pat

    resolved_base_url = (req.llm_base_url or "").strip() or preset.default_base_url
    tier_models = resolve_tier_models(preset.id, req.llm_tier)
    enc_llm_key = (
        container.cipher.encrypt(req.llm_api_key.strip(), associated_data="instance:default")
        if req.llm_api_key.strip()
        else None
    )

    inst.deployment_mode = "solo"
    inst.onboarding_completed = True
    inst.solo_password_hash = hash_secret(req.admin_password)
    inst.setup_token_hash = None
    inst.llm_provider_preset = preset.id
    inst.llm_base_url = resolved_base_url
    inst.encrypted_llm_api_key = enc_llm_key
    inst.llm_tier = req.llm_tier
    inst.model_overrides_json = tier_models
    inst.default_ui_language = req.default_ui_language

    ts_row = (
        await session.execute(select(TenantSetting).where(TenantSetting.user_id == user.id))
    ).scalar_one_or_none()
    if ts_row is None:
        ts_row = TenantSetting(user_id=user.id)
        session.add(ts_row)
    ts_row.sub2api_base_url = resolved_base_url
    if req.llm_api_key.strip():
        ts_row.encrypted_sub2api_key = container.cipher.encrypt(
            req.llm_api_key.strip(), associated_data=user.id
        )
    ts_row.model_overrides_json = tier_models

    first_repo_payload: dict[str, Any] | None = None
    if req.first_repo_full_name and "/" in req.first_repo_full_name:
        cleaned_full = req.first_repo_full_name.strip().strip("/")
        owner, name = [p.strip() for p in cleaned_full.rsplit("/", 1)]
        full_name = f"{owner}/{name}"
        pack = container.pack_registry.resolve_for_repo(full_name)
        if is_gitlab_solo:
            repo_api_base = gl_api_base
            repo_web_base = derive_gitlab_web_base(gl_api_base)
        else:
            repo_api_base = normalize_github_api_base(
                req.forge_api_base_url or container.settings.forge_api_base_url
            )
            repo_web_base = derive_forge_web_base(repo_api_base)
        repo = Repository(
            tenant_id=user.id,
            owner=owner,
            name=name,
            full_name=full_name,
            default_branch=pack.manifest.default_base_branch,
            pack_id=pack.pack_id,
            patrol_enabled=True,
            patrol_cron=container.settings.default_patrol_cron,
            is_community_shared=False,
            forge_type="gitlab" if is_gitlab_solo else "github",
            forge_api_base_url=gl_api_base if is_gitlab_solo else req.forge_api_base_url,
            review_language="auto",
            sandbox_mode="auto",
            clone_url=f"{repo_web_base}/{full_name}.git",
        )
        session.add(repo)
        await session.flush()
        first_repo_payload = {
            "id": repo.id,
            "full_name": repo.full_name,
            "pack_id": repo.pack_id,
            "forge_type": repo.forge_type,
        }
        try:
            if is_gitlab_solo:
                async with GitLabForgeProvider(
                    raw_pat,
                    api_base_url=gl_api_base,
                    ca_bundle=container.settings.forge_ca_bundle or None,
                ) as gl_sync:
                    snaps = await gl_sync.list_open_pulls(owner, name, per_page=50)
            else:
                snaps = await fetch_public_or_authed_open_pulls(
                    owner,
                    name,
                    access_token=raw_pat,
                    per_page=50,
                    max_pages=2,
                    request_timeout=10.0,
                    api_base=repo_api_base,
                    ca_bundle=container.settings.forge_ca_bundle or None,
                )
            for snap in snaps:
                session.add(
                    PullRequestRecord(
                        repository_id=repo.id,
                        pr_number=snap.number,
                        title=snap.title,
                        body=snap.body,
                        author_login=snap.author,
                        author_avatar_url=snap.author_avatar_url
                        or ("" if is_gitlab_solo else f"https://avatars.githubusercontent.com/{snap.author}"),
                        state="merged" if snap.merged else snap.state,
                        draft=snap.draft,
                        html_url=snap.html_url,
                        base_branch=snap.base_branch,
                        base_sha=snap.base_sha,
                        head_branch=snap.head_branch,
                        head_sha=snap.head_sha,
                        additions=snap.additions,
                        deletions=snap.deletions,
                        changed_files=snap.changed_files,
                        has_conflict=(snap.mergeable is False or snap.mergeable_state == "dirty"),
                        ci_status=snap.ci_status_hint or "pending",
                        ci_summary_json=snap.ci_summary_hint or {},
                        labels_json=snap.labels,
                        github_updated_at=snap.updated_at,
                    )
                )
        except Exception as exc:
            logger.debug("Initial PR sync during solo onboarding skipped: %s", exc)

    await session.flush()

    jwt_token = create_session_token(
        user_id=user.id,
        github_login=user.github_login,
        secret_key=container.settings.app_secret_key,
    )
    response.set_cookie(
        "dr_session",
        jwt_token,
        httponly=True,
        samesite="lax",
        secure=is_https_web_origin(container.settings),
        max_age=86400 * 7,
    )
    return {
        "ok": True,
        "access_token": jwt_token,
        "token_type": "bearer",
        "deployment_mode": "solo",
        "github_login": user.github_login,
        "first_repo": first_repo_payload,
    }


@router.post("/auth/solo/login")
async def solo_password_login(
    req: SoloLoginRequest,
    request: Request,
    response: Response,
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Authenticate Solo Mode owner via admin password (brute-force rate limited)."""
    client_ip = extract_client_ip(request)
    rate_key = f"solo_login:{client_ip}"
    allowed, retry_after = AUTH_RATE_LIMITER.check_allowed(rate_key)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed login attempts. Please retry after {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )

    inst, _ = await ensure_instance_config(session, container.settings)
    if not inst.onboarding_completed or not inst.solo_password_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Solo password login is not initialized on this instance.",
        )
    if not verify_secret(req.password, inst.solo_password_hash):
        AUTH_RATE_LIMITER.record_failure(rate_key)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect administrator password.",
        )
    AUTH_RATE_LIMITER.record_success(rate_key)

    owner = (
        await session.execute(
            select(User)
            .where(User.role == UserRole.ADMIN.value)
            .order_by(User.is_local_solo_owner.desc(), User.created_at.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if owner is None:
        raise HTTPException(status_code=404, detail="Admin owner account not found.")

    jwt_token = create_session_token(
        user_id=owner.id,
        github_login=owner.github_login,
        secret_key=container.settings.app_secret_key,
    )
    response.set_cookie(
        "dr_session",
        jwt_token,
        httponly=True,
        samesite="lax",
        secure=is_https_web_origin(container.settings),
        max_age=86400 * 7,
    )
    return {
        "ok": True,
        "access_token": jwt_token,
        "token_type": "bearer",
        "github_login": owner.github_login,
        "deployment_mode": inst.deployment_mode,
    }


@router.post("/setup/mode")
async def update_deployment_mode(
    req: UpgradeDeploymentModeRequest,
    _admin: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Upgrade between Solo Mode and Community/Team Mode or rotate Solo admin password."""
    inst, _ = await ensure_instance_config(session, container.settings)
    if req.deployment_mode == "community" and not container.settings.has_any_oauth_provider:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Community mode requires GitHub OAuth, GitLab OAuth2, or OIDC SSO credentials in environment.",
        )
    inst.deployment_mode = req.deployment_mode
    inst.onboarding_completed = True
    if req.new_admin_password:
        inst.solo_password_hash = hash_secret(req.new_admin_password)
    await session.flush()
    return {"ok": True, "deployment_mode": inst.deployment_mode}


@router.get("/llm/presets")
async def list_llm_provider_presets() -> dict[str, Any]:
    """Public list of built-in LLM provider presets and 3-tier role defaults."""
    return {"presets": serialize_provider_presets()}


@router.post("/llm/test")
async def test_llm_connectivity(
    req: LLMTestRequest,
    request: Request,
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    """Lightweight connectivity probe against the selected LLM provider endpoint."""
    enforce_llm_rate_limit(
        request,
        user_id=None,
        tier="interactive",
        endpoint="setup_llm_test",
        limit_rpm=container.settings.llm_interactive_rpm,
    )
    preset = get_provider_preset(req.provider_preset)
    base_url = ((req.base_url or "").strip() or preset.default_base_url).rstrip("/")
    api_key = req.api_key.strip()
    if preset.requires_api_key and not api_key:
        return {"ok": False, "latency_ms": 0, "detail": f"{preset.name} requires an API key."}

    started = time.perf_counter()
    guard = NoMergeGuardTransport()
    try:
        async with httpx.AsyncClient(transport=guard, timeout=12.0) as client:
            if preset.protocol == "anthropic":
                url = f"{base_url[:-3] if base_url.endswith('/v1') else base_url}/v1/models"
                resp = await client.get(
                    url,
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                    },
                )
            elif preset.protocol == "google_genai":
                url = "https://generativelanguage.googleapis.com/v1beta/models"
                resp = await client.get(url, params={"key": api_key})
            else:
                openai_base = base_url if base_url.endswith("/v1") else f"{base_url}/v1"
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                resp = await client.get(f"{openai_base}/models", headers=headers)

        latency_ms = int((time.perf_counter() - started) * 1000)
        if resp.status_code in (200, 201):
            return {
                "ok": True,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "provider": preset.id,
                "detail": "Connected successfully",
            }
        return {
            "ok": False,
            "status_code": resp.status_code,
            "latency_ms": latency_ms,
            "provider": preset.id,
            "detail": f"Provider returned HTTP {resp.status_code}: {resp.text[:200]}",
        }
    except Exception as exc:
        latency_ms = int((time.perf_counter() - started) * 1000)
        return {
            "ok": False,
            "status_code": 0,
            "latency_ms": latency_ms,
            "provider": preset.id,
            "detail": str(exc),
        }
