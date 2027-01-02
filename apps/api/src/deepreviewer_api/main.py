"""FastAPI Control Plane entrypoint for DeepReviewer."""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from reviewer_core.config import Settings, get_settings, validate_production_secrets
from reviewer_core.persistence import ReviewRun, ReviewStatus
from reviewer_core.sandbox import WorkspaceRuntime
from sqlalchemy import select, text

from deepreviewer_api.deps import AppContainer, build_container
from deepreviewer_api.routes import (
    admin,
    analytics,
    auth,
    conflicts_and_patrol,
    metrics,
    notifications,
    pr_autofix,
    pr_context,
    pr_copilot,
    prs,
    repo_learning,
    repo_profiles,
    repositories,
    reviews,
    setup,
    webhooks,
    workspaces,
)
from deepreviewer_api.routes import settings as settings_routes
from reviewer_core import __version__ as DEEPRV_VERSION

logger = logging.getLogger(__name__)


def create_app(
    *,
    settings: Settings | None = None,
    runtime_override: WorkspaceRuntime | None = None,
    launch_dbos: bool = False,
) -> FastAPI:
    cfg = settings or get_settings()
    secret_issues = validate_production_secrets(cfg)
    if secret_issues:
        logger.warning(
            "Security notice (APP_ENV=%s): %s Set strong APP_SECRET_KEY and TOKEN_ENCRYPTION_KEY before production exposure.",
            cfg.app_env,
            "; ".join(secret_issues),
        )
    container: AppContainer = build_container(
        cfg, runtime_override=runtime_override, enable_dbos=launch_dbos
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await container.db.create_tables()
        await container.persistence.setup()
        # Ensure InstanceConfig singleton exists & log one-time Setup Token for fresh Solo installs
        try:
            async with container.db.session() as init_sess:
                inst, generated_token = await setup.ensure_instance_config(
                    init_sess, container.settings
                )
                if generated_token:
                    logger.warning(
                        "\n"
                        "==================================================================\n"
                        " DeepReviewer Solo Quickstart — One-Time Setup Token:\n"
                        "   %s\n"
                        " Open %s in your browser to finish 60-second setup.\n"
                        "==================================================================",
                        generated_token,
                        container.settings.web_base_url,
                    )
                else:
                    logger.info(
                        "InstanceConfig ready (mode=%s, onboarding_completed=%s)",
                        inst.deployment_mode,
                        inst.onboarding_completed,
                    )
        except Exception as exc:
            logger.warning("InstanceConfig initialization skipped: %s", exc)
        # Recover any orphaned QUEUED/RUNNING review runs left behind by an abrupt server restart
        try:
            async with container.db.session() as recovery_sess:
                orphaned = list(
                    (
                        await recovery_sess.execute(
                            select(ReviewRun).where(
                                ReviewRun.status.in_(
                                    [ReviewStatus.QUEUED.value, ReviewStatus.RUNNING.value]
                                )
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if orphaned:
                    now = datetime.now(UTC)
                    for r in orphaned:
                        r.status = ReviewStatus.FAILED.value
                        r.error_message = "服务重启中断了该轮后台审查，可点击「重新发起审查」继续。"
                        r.completed_at = now
                    await recovery_sess.flush()
                    logger.info("Recovered %d orphaned running review run(s) on startup", len(orphaned))
        except Exception as exc:
            logger.warning("Startup orphaned review recovery skipped: %s", exc)
        if launch_dbos:
            await container.dbos_controller.init_and_launch_async(
                db=container.db,
                lifecycle=container.lifecycle,
                patrol_service=container.patrol_service,
                cipher=container.cipher,
                orchestrator=container.orchestrator,
            )
        app.state.container = container
        yield
        if launch_dbos:
            container.dbos_controller.shutdown()
        await container.persistence.close()
        await container.db.close()

    app = FastAPI(
        title="DeepReviewer API",
        version=DEEPRV_VERSION,
        description="Self-Hosted Zero-Webhook OSS AI Code Review Workbench",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[cfg.web_base_url, "http://localhost:3000", "http://127.0.0.1:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    _MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    def _normalize_origin(raw: str) -> str:
        text_val = (raw or "").strip()
        if not text_val or text_val.lower() == "null":
            return ""
        parsed = urlparse(text_val)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return ""
        return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"

    def _allowed_csrf_origins(request: Request) -> set[str]:
        origins: set[str] = set()
        web_norm = _normalize_origin(cfg.web_base_url)
        if web_norm:
            origins.add(web_norm)
        if cfg.enable_dev_auth:
            origins.update({"http://localhost:3000", "http://127.0.0.1:3000"})
        for hdr in ("host", "x-forwarded-host"):
            raw_host = (request.headers.get(hdr) or "").split(",")[0].strip().lower()
            if raw_host:
                origins.add(f"http://{raw_host}")
                origins.add(f"https://{raw_host}")
        return origins

    @app.middleware("http")
    async def _csrf_and_security_headers_middleware(request: Request, call_next: Any) -> Any:
        # Browser-grade Cookie CSRF Origin/Referer/Sec-Fetch-Site protection on mutating requests.
        if (
            request.method.upper() in _MUTATING_METHODS
            and not request.url.path.startswith("/api/webhooks/")
            and request.cookies.get("dr_session")
            and not (request.headers.get("authorization") or "").strip()
        ):
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
            if sec_fetch_site == "cross-site":
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "CSRF check failed: cross-site cookie mutation rejected."},
                )
            allowed = _allowed_csrf_origins(request)
            origin_hdr = request.headers.get("origin")
            referer_hdr = request.headers.get("referer")
            if origin_hdr is not None:
                if _normalize_origin(origin_hdr) not in allowed:
                    return JSONResponse(
                        status_code=status.HTTP_403_FORBIDDEN,
                        content={"detail": "CSRF check failed: disallowed Origin header."},
                    )
            elif referer_hdr is not None and _normalize_origin(referer_hdr) not in allowed:
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "CSRF check failed: disallowed Referer header."},
                )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    async def _probe_db() -> tuple[bool, float, str | None]:
        t0 = time.monotonic()
        try:
            async with container.db.session() as probe_sess:
                await probe_sess.execute(text("SELECT 1"))
            return True, round((time.monotonic() - t0) * 1000.0, 2), None
        except Exception as exc:
            return False, round((time.monotonic() - t0) * 1000.0, 2), str(exc)[:200]

    @app.get("/api/health", tags=["system"])
    async def health() -> dict[str, Any]:
        db_ok, db_ms, db_err = await _probe_db()
        return {
            "status": "ok" if db_ok else "degraded",
            "service": "deepreviewer-api",
            "version": DEEPRV_VERSION,
            "db_ok": db_ok,
            "db_latency_ms": db_ms,
            "db_error": db_err,
            "sandbox_driver": container.runtime.driver_name,
            "sandbox_network_mode": container.settings.sandbox_network_mode,
            "packs_loaded": [p.pack_id for p in container.pack_registry.list_packs()],
            "langgraph_postgres": container.persistence.is_postgres,
            "dbos_launched": container.dbos_controller.launched,
            "zero_trust_no_merge": True,
            "secrets_hardened": cfg.secrets_hardened,
        }

    @app.get("/api/health/ready", tags=["system"])
    async def readiness() -> JSONResponse:
        db_ok, db_ms, db_err = await _probe_db()
        payload = {
            "ready": db_ok,
            "db_ok": db_ok,
            "db_latency_ms": db_ms,
            "db_error": db_err,
        }
        return JSONResponse(
            status_code=status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload,
        )

    app.include_router(setup.router)
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(analytics.router)
    app.include_router(pr_copilot.router)
    app.include_router(pr_autofix.router)
    app.include_router(pr_context.router)
    app.include_router(prs.router)
    app.include_router(settings_routes.router)
    app.include_router(repositories.router)
    app.include_router(repo_learning.router)
    app.include_router(repo_profiles.router)
    app.include_router(reviews.router)
    app.include_router(workspaces.router)
    app.include_router(conflicts_and_patrol.router)
    app.include_router(notifications.router)
    app.include_router(webhooks.router)
    app.include_router(metrics.router)
    return app


app = create_app()
