"""Self-hosted operational CLI for DeepReviewer (`python -m deepreviewer_api.cli`).

Commands:
  reset-password          Reset Solo Quickstart admin password cleanly in PostgreSQL.
  regenerate-setup-token  Generate a new one-time `dr_setup_...` token for incomplete Solo instances.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

from reviewer_core.config import get_settings
from reviewer_core.persistence import DatabaseManager, InstanceConfig
from reviewer_core.security import generate_setup_token, hash_secret


async def reset_solo_admin_password(
    *,
    database_url: str,
    new_password: str,
) -> bool:
    """Persist a new scrypt password hash on `InstanceConfig(id='default')`."""
    if len(new_password) < 8:
        raise ValueError("Admin password must be at least 8 characters long.")
    db = DatabaseManager(database_url)
    try:
        async with db.session() as session:
            cfg = await session.get(InstanceConfig, "default")
            if cfg is None:
                cfg = InstanceConfig(
                    id="default",
                    deployment_mode="solo",
                    onboarding_completed=True,
                )
                session.add(cfg)
            cfg.solo_password_hash = hash_secret(new_password)
            await session.flush()
            return True
    finally:
        await db.close()


async def regenerate_solo_setup_token(*, database_url: str) -> str:
    """Create and persist a fresh one-time `dr_setup_...` token for Solo onboarding."""
    db = DatabaseManager(database_url)
    try:
        async with db.session() as session:
            cfg = await session.get(InstanceConfig, "default")
            if cfg is None:
                cfg = InstanceConfig(
                    id="default",
                    deployment_mode="solo",
                    onboarding_completed=False,
                )
                session.add(cfg)
            raw_token = generate_setup_token()
            cfg.setup_token_hash = hash_secret(raw_token)
            cfg.onboarding_completed = False
            cfg.deployment_mode = "solo"
            await session.flush()
            return raw_token
    finally:
        await db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="deepreviewer-cli",
        description="DeepReviewer self-hosted administration CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_reset = sub.add_parser("reset-password", help="Reset Solo Quickstart admin password")
    p_reset.add_argument(
        "--password",
        default="",
        help="New admin password (min 8 chars). If omitted, prompts securely via TTY.",
    )

    sub.add_parser(
        "regenerate-setup-token",
        help="Regenerate a one-time Setup Token for Solo onboarding",
    )

    args = parser.parse_args(argv)
    settings = get_settings()

    if args.command == "reset-password":
        pw = args.password or getpass.getpass("New Solo admin password (min 8 chars): ")
        try:
            asyncio.run(reset_solo_admin_password(database_url=settings.database_url, new_password=pw))
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        print("Solo admin password updated successfully.")
        return 0

    if args.command == "regenerate-setup-token":
        token = asyncio.run(regenerate_solo_setup_token(database_url=settings.database_url))
        print("New One-Time Setup Token:")
        print(f"  {token}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
