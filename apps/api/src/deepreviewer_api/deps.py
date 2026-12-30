"""FastAPI application dependency container, 3-tier RBAC, and strict per-user GitHub OAuth helpers."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from deepreviewer_worker.workflows import (
    DBOSRuntimeController,
    PatrolService,
    StaggeredPRMergePoller,
)
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from reviewer_core.agent import (
    MemoryFeedbackService,
    ReviewPipelineOrchestrator,
    resolve_effective_repo_role,
)
from reviewer_core.config import Settings, get_settings
from reviewer_core.forge import (
    ForgeProvider,
    GitHubForgeProvider,
    GitLabForgeProvider,
    normalize_github_api_base,
)
from reviewer_core.github_gateway import GitHubGateway, check_user_github_repo_permission
from reviewer_core.observability import TraceEventBus
from reviewer_core.persistence import (
    ApiToken,
    DatabaseManager,
    GitHubCredential,
    InstanceConfig,
    LangGraphPersistence,
    Repository,
    User,
    UserRole,
)
from reviewer_core.sandbox import (
    GitMirrorWorktreeManager,
    WorkspaceLifecycleService,
    WorkspaceRuntime,
    build_workspace_runtime,
)
from reviewer_core.security import (
    API_TOKEN_PREFIX,
    TokenCipher,
    decode_session_token,
    hash_api_token,
    refresh_gitlab_oauth_token_if_needed,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pack_sdk import PackRegistry

_bearer = HTTPBearer(auto_error=False)
logger = logging.getLogger(__name__)


def is_https_web_origin(cfg: Settings) -> bool:
    """Return True when the configured public web base URL uses HTTPS (enforces `Secure` cookies)."""
    return (cfg.web_base_url or "").strip().lower().startswith("https://")


@dataclass
class AppContainer:
    settings: Settings
    db: DatabaseManager
    persistence: LangGraphPersistence
    pack_registry: PackRegistry
    git_manager: GitMirrorWorktreeManager
    runtime: WorkspaceRuntime
    lifecycle: WorkspaceLifecycleService
    event_bus: TraceEventBus
    orchestrator: ReviewPipelineOrchestrator
    cipher: TokenCipher
    memory_feedback: MemoryFeedbackService
    patrol_service: PatrolService
    merge_poller: StaggeredPRMergePoller
    dbos_controller: DBOSRuntimeController


def build_container(
    settings: Settings | None = None,
    *,
    runtime_override: WorkspaceRuntime | None = None,
    enable_dbos: bool = True,
) -> AppContainer:
    cfg = settings or get_settings()
    db = DatabaseManager(cfg.database_url)
    persistence = LangGraphPersistence(cfg.langgraph_pg_uri)
    pack_registry = PackRegistry(cfg.packs_dir)
    git_manager = GitMirrorWorktreeManager(cfg.git_mirror_root_dir, cfg.workspace_root_dir)
    runtime = runtime_override or build_workspace_runtime(
        cfg.sandbox_driver,
        docker_host=cfg.docker_host,
        oci_runtime=cfg.docker_oci_runtime,
        opensandbox_url=cfg.opensandbox_server_url,
        opensandbox_api_key=cfg.opensandbox_api_key,
    )
    lifecycle = WorkspaceLifecycleService(
        git_manager=git_manager,
        runtime=runtime,
        suspend_ttl_hours=cfg.workspace_suspend_ttl_hours,
    )
    event_bus = TraceEventBus(db=db)
    orchestrator = ReviewPipelineOrchestrator(
        settings=cfg,
        pack_registry=pack_registry,
        lifecycle_service=lifecycle,
        git_manager=git_manager,
        runtime=runtime,
        persistence=persistence,
        event_bus=event_bus,
    )
    cipher = TokenCipher(cfg.token_encryption_key)
    memory_feedback = MemoryFeedbackService(persistence)
    patrol_service = PatrolService(
        pack_registry=pack_registry,
        cipher=cipher,
        web_base_url=cfg.web_base_url,
    )
    merge_poller = StaggeredPRMergePoller(
        cipher=cipher,
        stagger_seconds=cfg.pr_merge_poll_stagger_seconds,
        min_rate_limit=cfg.pr_merge_poll_min_rate_limit,
    )
    dbos_controller = DBOSRuntimeController(cfg) if enable_dbos else DBOSRuntimeController(cfg)
    return AppContainer(
        settings=cfg,
        db=db,
        persistence=persistence,
        pack_registry=pack_registry,
        git_manager=git_manager,
        runtime=runtime,
        lifecycle=lifecycle,
        event_bus=event_bus,
        orchestrator=orchestrator,
        cipher=cipher,
        memory_feedback=memory_feedback,
        patrol_service=patrol_service,
        merge_poller=merge_poller,
        dbos_controller=dbos_controller,
    )


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


async def get_db_session(container: Annotated[AppContainer, Depends(get_container)]):
    async with container.db.session() as session:
        yield session


async def get_current_user(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> User:
    token = creds.credentials if creds else request.cookies.get("dr_session")
    if not token:
        token = request.query_params.get("token")
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        )

    # Personal API Token (`drv_...`) path for headless CLI / IDE MCP clients
    if token.startswith(API_TOKEN_PREFIX):
        digest = hash_api_token(token)
        tok_row = (
            await session.execute(select(ApiToken).where(ApiToken.token_hash == digest))
        ).scalar_one_or_none()
        now = datetime.now(UTC)
        if tok_row is None or tok_row.revoked_at is not None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or revoked API token",
            )
        if tok_row.expires_at is not None and tok_row.expires_at <= now:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="API token has expired",
            )
        user = await session.get(User, tok_row.user_id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
            )
        tok_row.last_used_at = now
        await session.flush()
        request.state.auth_via_api_token = True
        request.state.api_token_scopes = list(tok_row.scopes_json or [])
        return user

    request.state.auth_via_api_token = False
    try:
        payload = decode_session_token(token, secret_key=container.settings.app_secret_key)
        user_id = str(payload["sub"])
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid session token: {exc}"
        ) from exc

    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


async def get_optional_current_user(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> User | None:
    """Return the authenticated User if a valid cookie/Bearer credential is present, else None."""
    try:
        return await get_current_user(request, creds, container, session)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            return None
        raise


async def require_interactive_human_session(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Block Personal API Tokens (`drv_...`) from human-only forge write or token-management endpoints."""
    if getattr(request.state, "auth_via_api_token", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Personal API Tokens (drv_...) cannot perform human-only forge write actions "
                "(publish, approve, merge, branch push) or manage API tokens. Sign in via the web workbench."
            ),
        )
    return user


def is_admin_user(user: User) -> bool:
    return user.role == UserRole.ADMIN.value


def is_maintainer_or_admin_user(user: User) -> bool:
    return user.role in {UserRole.ADMIN.value, UserRole.MAINTAINER.value}


async def require_admin(user: Annotated[User, Depends(get_current_user)]) -> User:
    if not is_admin_user(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅平台管理员 (admin) 可访问系统配置、专家套件与用户权限管理。",
        )
    return user


async def require_maintainer_or_admin(user: Annotated[User, Depends(get_current_user)]) -> User:
    if not is_maintainer_or_admin_user(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅平台管理员或社区维护者 (maintainer) 可执行此全局管理操作。",
        )
    return user


def can_view_repository(user: User, repo: Repository) -> bool:
    return repo.tenant_id == user.id or bool(repo.is_community_shared)


def can_access_pr_for_user(user: User, repo: Repository, pr_author: str) -> bool:
    """Enforce multi-tenant & community contributor PR visibility rules (with GitHub permission auto-mapping)."""
    if repo.tenant_id == user.id and is_admin_user(user):
        return True
    if not repo.is_community_shared:
        return repo.tenant_id == user.id
    effective_role = resolve_effective_repo_role(user, repo)
    if effective_role in {UserRole.ADMIN.value, UserRole.MAINTAINER.value}:
        return True
    return pr_author.strip().lower() == user.github_login.strip().lower()


async def get_user_own_decrypted_github_token(
    user: User,
    container: AppContainer,
    session: AsyncSession,
    *,
    prefer_pat: bool = False,
) -> str | None:
    """Strictly load ONLY `user.id`'s own GitHub token (never cross-shared). Optionally prefers personal Classic PAT for org write ops."""
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    if cred is None:
        return None
    if prefer_pat and cred.encrypted_pat_token:
        pat = container.cipher.decrypt(cred.encrypted_pat_token, associated_data=user.id)
        if pat:
            return pat
    token = container.cipher.decrypt(cred.encrypted_access_token, associated_data=user.id)
    return token or None


async def get_optional_github_gateway(
    user: User,
    container: AppContainer,
    session: AsyncSession,
    *,
    prefer_pat: bool = False,
    api_base_url: str | None = None,
) -> GitHubGateway | None:
    """Return a NoMergeGuardTransport-protected GitHubGateway bound strictly to `user`'s own GitHub token."""
    token = await get_user_own_decrypted_github_token(
        user, container, session, prefer_pat=prefer_pat
    )
    if not token or token.startswith("gho_demo_"):
        return None
    resolved_base = normalize_github_api_base(
        api_base_url or container.settings.forge_api_base_url or None
    )
    return GitHubGateway(token, api_base=resolved_base)


async def get_user_own_decrypted_gitlab_token(
    user: User,
    container: AppContainer,
    session: AsyncSession,
) -> tuple[str | None, str | None]:
    """Return `(gitlab_pat_or_oauth, gitlab_base_url)` belonging strictly to `user` (auto-refreshing OAuth2 if near expiry)."""
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    if cred is None or not cred.encrypted_gitlab_pat_token:
        return None, None
    cfg = container.settings
    pat = await refresh_gitlab_oauth_token_if_needed(
        cred=cred,
        user_id=user.id,
        cipher=container.cipher,
        gitlab_oauth_base_url=cfg.gitlab_oauth_base_url,
        gitlab_oauth_client_id=cfg.gitlab_oauth_client_id,
        gitlab_oauth_client_secret=cfg.gitlab_oauth_client_secret,
        gitlab_oauth_redirect_uri=cfg.gitlab_oauth_redirect_uri,
        ca_bundle=cfg.forge_ca_bundle or None,
    )
    await session.flush()
    return (pat or None), (cred.gitlab_base_url or None)


async def get_user_own_decrypted_forge_token(
    user: User,
    repo: Repository,
    container: AppContainer,
    session: AsyncSession,
    *,
    prefer_pat: bool = False,
) -> str | None:
    """Return `user`'s own decrypted GitHub or GitLab token matching `repo.forge_type`."""
    if (repo.forge_type or "github").strip().lower() == "gitlab":
        gl_token, _ = await get_user_own_decrypted_gitlab_token(user, container, session)
        return gl_token
    return await get_user_own_decrypted_github_token(
        user, container, session, prefer_pat=prefer_pat
    )


async def get_optional_forge_provider(
    user: User,
    repo: Repository,
    container: AppContainer,
    session: AsyncSession,
    *,
    prefer_pat: bool = False,
) -> ForgeProvider | None:
    """Return a ForgeProvider bound strictly to `user`'s own token and `repo`'s forge base URL."""
    if (repo.forge_type or "github").strip().lower() == "gitlab":
        gl_token, gl_base = await get_user_own_decrypted_gitlab_token(user, container, session)
        if not gl_token:
            return None
        return GitLabForgeProvider(
            gl_token,
            api_base_url=repo.forge_api_base_url or gl_base or None,
            ca_bundle=container.settings.forge_ca_bundle or None,
        )
    token = await get_user_own_decrypted_github_token(
        user, container, session, prefer_pat=prefer_pat
    )
    if not token or token.startswith("gho_demo_"):
        return None
    return GitHubForgeProvider(
        token,
        api_base_url=repo.forge_api_base_url or container.settings.forge_api_base_url or None,
        ca_bundle=container.settings.forge_ca_bundle or None,
    )


async def get_instance_config(session: AsyncSession) -> InstanceConfig | None:
    return await session.get(InstanceConfig, "default")


async def resolve_user_own_github_repo_permission(
    user: User,
    repo: Repository,
    container: AppContainer,
    session: AsyncSession,
) -> str:
    """Determine `user`'s OWN forge account permission (`admin`|`maintain`|`write`|`triage`|`read`) on `repo`."""
    cached = dict(user.github_repo_permissions_json or {})
    if (repo.forge_type or "github").strip().lower() == "gitlab":
        gl_token, gl_base = await get_user_own_decrypted_gitlab_token(user, container, session)
        if gl_token:
            try:
                async with GitLabForgeProvider(
                    gl_token,
                    api_base_url=repo.forge_api_base_url or gl_base or None,
                    ca_bundle=container.settings.forge_ca_bundle or None,
                ) as gl:
                    perm = await gl.get_repo_permission(repo.owner, repo.name)
                cached[repo.full_name] = perm
                user.github_repo_permissions_json = cached
                await session.flush()
                return perm
            except Exception as exc:
                logger.debug("Falling back to cached GitLab repo permission for %s: %s", repo.full_name, exc)
        return cached.get(repo.full_name, "admin" if user.role == UserRole.ADMIN.value else "read")

    token = await get_user_own_decrypted_github_token(user, container, session)
    if token and not token.startswith("gho_demo_"):
        try:
            perm = await check_user_github_repo_permission(
                repo.owner, repo.name, access_token=token
            )
            cached[repo.full_name] = perm
            user.github_repo_permissions_json = cached
            await session.flush()
            return perm
        except Exception as exc:
            logger.debug("Falling back to cached GitHub repo permission for %s: %s", repo.full_name, exc)
    return cached.get(repo.full_name, "read")
