"""Standalone DBOS worker process entrypoint."""

from __future__ import annotations

import asyncio
import logging
import signal

from reviewer_core.agent import ReviewPipelineOrchestrator
from reviewer_core.config import get_settings, validate_production_secrets
from reviewer_core.observability import TraceEventBus
from reviewer_core.persistence import DatabaseManager, LangGraphPersistence
from reviewer_core.sandbox import (
    GitMirrorWorktreeManager,
    WorkspaceLifecycleService,
    build_workspace_runtime,
)
from reviewer_core.security import TokenCipher

from deepreviewer_worker.workflows import DBOSRuntimeController, PatrolService
from pack_sdk import PackRegistry
from reviewer_core import __version__ as DEEPRV_VERSION

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


async def run_worker() -> None:
    settings = get_settings()
    validate_production_secrets(settings)
    db = DatabaseManager(settings.database_url)
    await db.create_tables()
    persistence = LangGraphPersistence(settings.langgraph_pg_uri)
    await persistence.setup()
    pack_registry = PackRegistry(settings.packs_dir)
    cipher = TokenCipher(settings.token_encryption_key)
    git_mgr = GitMirrorWorktreeManager(settings.git_mirror_root_dir, settings.workspace_root_dir)
    runtime = build_workspace_runtime(
        settings.sandbox_driver,
        docker_host=settings.docker_host,
        oci_runtime=settings.docker_oci_runtime,
        opensandbox_url=settings.opensandbox_server_url,
        opensandbox_api_key=settings.opensandbox_api_key,
    )
    lifecycle = WorkspaceLifecycleService(
        git_manager=git_mgr,
        runtime=runtime,
        suspend_ttl_hours=settings.workspace_suspend_ttl_hours,
    )
    event_bus = TraceEventBus(db=db)
    orchestrator = ReviewPipelineOrchestrator(
        settings=settings,
        pack_registry=pack_registry,
        lifecycle_service=lifecycle,
        git_manager=git_mgr,
        runtime=runtime,
        persistence=persistence,
        event_bus=event_bus,
    )
    patrol_service = PatrolService(
        pack_registry=pack_registry,
        cipher=cipher,
        web_base_url=settings.web_base_url,
    )
    controller = DBOSRuntimeController(settings)
    await controller.init_and_launch_async(
        db=db,
        lifecycle=lifecycle,
        patrol_service=patrol_service,
        cipher=cipher,
        orchestrator=orchestrator,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)
    logger.info(
        "DeepReviewer DBOS Worker v%s running (driver=%s, auto_review=%s, cron=%s). Waiting for tasks...",
        DEEPRV_VERSION,
        settings.sandbox_driver,
        settings.auto_review_enabled,
        settings.auto_review_cron,
    )
    await stop_event.wait()
    controller.shutdown()
    await persistence.close()
    await db.close()


if __name__ == "__main__":
    asyncio.run(run_worker())
