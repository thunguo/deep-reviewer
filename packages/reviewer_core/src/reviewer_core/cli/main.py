"""Console entrypoint for `deepreviewer` local & headless CI CLI."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Literal, cast

from reviewer_core import __version__ as DEEPRV_VERSION
from reviewer_core.cli.local_review import (
    FailOnLevel,
    LocalReviewOptions,
    OutputFormat,
    format_local_review_output,
    run_local_review,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deepreviewer",
        description="DeepReviewer CLI — Zero-DB, zero-Docker local & headless CI code review engine.",
    )
    parser.add_argument(
        "--version", action="version", version=f"deepreviewer {DEEPRV_VERSION}"
    )
    sub = parser.add_subparsers(dest="command")

    db_mig = sub.add_parser(
        "db-migrate",
        help="Safely run Alembic migrations (auto-stamps legacy pre-Alembic databases before upgrading to head).",
    )
    db_mig.add_argument(
        "--database-url",
        default=None,
        help="Override DATABASE_URL for migration target.",
    )

    rev = sub.add_parser(
        "review",
        help="Review local git changes (working tree, --staged, or --base <ref>) with $0 deterministic audit + optional LLM.",
    )
    rev.add_argument(
        "--local",
        action="store_true",
        default=True,
        help="Run locally against the Git repository without Postgres or Docker (default).",
    )
    rev.add_argument(
        "--path",
        default=".",
        help="Path to the target Git repository (default: current directory).",
    )
    rev.add_argument(
        "--staged",
        action="store_true",
        help="Review staged changes only (`git diff --cached`), ideal for pre-commit hooks.",
    )
    rev.add_argument(
        "--base",
        default=None,
        help="Compare against base Git ref (`git diff <base>...HEAD`), ideal for CI pull request jobs.",
    )
    rev.add_argument(
        "--no-llm",
        action="store_true",
        help="Run $0 deterministic engine only (detect-secrets, pack norms, 5-lang AST & companion tests).",
    )
    rev.add_argument(
        "--preflight",
        action="store_true",
        help="Execute 5-language deterministic pre-flight compile/vet/lint checks locally.",
    )
    rev.add_argument(
        "--trust-local-config",
        action="store_true",
        help="Load `.deepreviewer/` and `AGENTS.md` from working tree instead of trusted `--base` commit.",
    )
    rev.add_argument(
        "--format",
        choices=("terminal", "markdown", "json", "sarif"),
        default="terminal",
        help="Output format (default: terminal). Use `sarif` for GitHub Code Scanning (SARIF 2.1.0).",
    )
    rev.add_argument(
        "--output",
        default=None,
        help="Write formatted report to a file path (in addition to exit code evaluation).",
    )
    rev.add_argument(
        "--fail-on",
        choices=("p0", "p1", "p2", "none"),
        default="p0",
        help="Return exit code 1 when any finding meets or exceeds this severity (default: p0).",
    )
    rev.add_argument(
        "--provider",
        default=None,
        help="LLM provider preset (openai, anthropic, google_genai, deepseek, openrouter, ollama, custom).",
    )
    rev.add_argument(
        "--tier",
        choices=("economy", "balanced", "deep"),
        default="balanced",
        help="Model routing tier (default: balanced).",
    )
    rev.add_argument(
        "--base-url",
        default=None,
        help="Optional custom LLM API base URL.",
    )
    rev.add_argument(
        "--api-key",
        default=None,
        help="Optional LLM API key (defaults to env vars like LLM_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY).",
    )
    rev.add_argument(
        "--lang",
        choices=("auto", "en", "zh"),
        default="auto",
        help="Review output language (default: auto).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "db-migrate":
        from reviewer_core.config import get_settings
        from reviewer_core.persistence.safe_migrate import run_safe_migrate

        db_url = args.database_url or get_settings().database_url
        res = run_safe_migrate(db_url)
        print(
            f"Safe migration complete: previous={res.previous_revision or 'none'}, "
            f"stamped={res.stamped_baseline or 'none'}, current={res.current_revision}"
        )
        return 0
    if args.command != "review":
        parser.print_help()
        return 0

    opts = LocalReviewOptions(
        repo_path=Path(args.path),
        staged=bool(args.staged),
        base_ref=args.base,
        no_llm=bool(args.no_llm),
        run_preflight=bool(args.preflight),
        trust_local_config=bool(args.trust_local_config),
        output_format=cast(OutputFormat, args.format),
        fail_on=cast(FailOnLevel, args.fail_on),
        provider_preset=args.provider,
        llm_tier=cast(Literal["economy", "balanced", "deep"], args.tier),
        llm_base_url=args.base_url,
        llm_api_key=args.api_key,
        review_language=cast(Literal["auto", "en", "zh"], args.lang),
    )

    try:
        result = run_local_review(opts)
    except Exception as exc:
        print(f"deepreviewer error: {exc}", file=sys.stderr)
        return 2

    rendered = format_local_review_output(result, opts.output_format)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)

    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
