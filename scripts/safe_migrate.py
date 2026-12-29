#!/usr/bin/env python3
"""Idempotent production database migration script (`scripts/safe_migrate.py`).

Safe to run against BOTH:
1. Brand-new empty PostgreSQL databases (runs 0001 -> head), and
2. Legacy production databases previously bootstrapped via SQLAlchemy `create_tables()`
   (auto-detects existing schema revision, stamps `alembic_version`, then upgrades cleanly to `head`).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from reviewer_core.config import get_settings
from reviewer_core.persistence.safe_migrate import run_safe_migrate


def main() -> int:
    db_url = os.environ.get("DATABASE_URL") or get_settings().database_url
    repo_root = Path(__file__).resolve().parent.parent
    result = run_safe_migrate(db_url, alembic_ini_path=repo_root / "alembic.ini")
    print(
        f"Safe migration complete: previous={result.previous_revision or 'none'}, "
        f"stamped={result.stamped_baseline or 'none'}, current={result.current_revision}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
