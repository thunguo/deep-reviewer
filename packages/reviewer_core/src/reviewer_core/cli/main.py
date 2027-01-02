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

    init_cmd = sub.add_parser(
        "init",
        help="Auto-detect repository language and non-destructively scaffold .deepreviewer/ (pack.yaml, checks.yaml, rubric.md).",
    )
    init_cmd.add_argument(
        "--path",
        default=".",
        help="Path to the target repository (default: current directory).",
    )
    init_cmd.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing files inside .deepreviewer/ instead of skipping them.",
    )

    doc_cmd = sub.add_parser(
        "doctor",
        help="Diagnose local toolchain (git, rg, docker), .deepreviewer/ config, Git hooks, LLM env, and optional remote server connectivity.",
    )
    doc_cmd.add_argument(
        "--path",
        default=".",
        help="Path to the target repository (default: current directory).",
    )
    doc_cmd.add_argument(
        "--url",
        default=None,
        help="Optional remote DeepReviewer instance URL (defaults to DEEPREVIEWER_URL).",
    )
    doc_cmd.add_argument(
        "--token",
        default=None,
        help="Optional Personal API Token drv_... (defaults to DEEPREVIEWER_API_TOKEN).",
    )
    doc_cmd.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output machine-readable JSON diagnostics.",
    )

    db_mig = sub.add_parser(
        "db-migrate",
        help="Safely run Alembic migrations (auto-stamps legacy pre-Alembic databases before upgrading to head).",
    )
    db_mig.add_argument(
        "--database-url",
        default=None,
        help="Override DATABASE_URL for migration target.",
    )

    mcp_cmd = sub.add_parser(
        "mcp",
        help="Start the DeepReviewer stdio MCP Server for Cursor, Claude Code, Antigravity, or Windsurf.",
    )
    mcp_cmd.add_argument(
        "--path",
        default=".",
        help="Default local Git repository path for local rules & diff reviews (default: current directory).",
    )
    mcp_cmd.add_argument(
        "--url",
        default=None,
        help="Optional remote DeepReviewer instance URL (or set DEEPREVIEWER_URL).",
    )
    mcp_cmd.add_argument(
        "--token",
        default=None,
        help="Optional Personal API Token drv_... (or set DEEPREVIEWER_API_TOKEN).",
    )

    inst_hooks = sub.add_parser(
        "install-hooks",
        help="Non-destructively install a $0 deterministic DeepReviewer Git hook (default: pre-commit).",
    )
    inst_hooks.add_argument(
        "--path",
        default=".",
        help="Path to the target Git repository (default: current directory).",
    )
    inst_hooks.add_argument(
        "--hook",
        choices=("pre-commit", "pre-push"),
        default="pre-commit",
        help="Git hook stage to install (default: pre-commit).",
    )
    inst_hooks.add_argument(
        "--fail-on",
        choices=("p0", "p1", "p2", "none"),
        default="p0",
        help="Severity threshold that blocks commit/push (default: p0).",
    )
    inst_hooks.add_argument(
        "--preflight",
        action="store_true",
        help="Also run local language pre-flight checks inside the hook.",
    )

    uninst_hooks = sub.add_parser(
        "uninstall-hooks",
        help="Cleanly remove DeepReviewer's marker block from Git hooks without harming existing hooks.",
    )
    uninst_hooks.add_argument(
        "--path",
        default=".",
        help="Path to the target Git repository (default: current directory).",
    )
    uninst_hooks.add_argument(
        "--hook",
        choices=("pre-commit", "pre-push", "all"),
        default="all",
        help="Git hook stage to uninstall (default: all).",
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
        choices=("terminal", "markdown", "json", "sarif", "gitlab-codequality"),
        default="terminal",
        help="Output format (default: terminal). Use `sarif` for GitHub Code Scanning or `gitlab-codequality` for GitLab MR widgets.",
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

    ev_cmd = sub.add_parser(
        "eval",
        help="Run Golden Eval Precision/Recall/F1 quality regression locally ($0 dataset) or against a remote workbench.",
    )
    ev_cmd.add_argument(
        "--dataset",
        default=None,
        help="Path to local Golden Eval JSON dataset file (runs $0 offline policy eval).",
    )
    ev_cmd.add_argument(
        "--checks-yaml",
        default=None,
        help="Optional candidate .deepreviewer/checks.yaml path for evaluation.",
    )
    ev_cmd.add_argument(
        "--remote-repo-id",
        default=None,
        help="Remote repository ID (uses DEEPREVIEWER_URL + DEEPREVIEWER_API_TOKEN).",
    )
    ev_cmd.add_argument(
        "--mode",
        choices=("policy_zero_cost", "llm_replay"),
        default="policy_zero_cost",
        help="Evaluation mode (default: policy_zero_cost).",
    )
    ev_cmd.add_argument(
        "--format",
        choices=("terminal", "json", "markdown"),
        default="terminal",
        help="Report output format (default: terminal).",
    )
    ev_cmd.add_argument("--url", default=None, help="Optional remote DeepReviewer URL.")
    ev_cmd.add_argument("--token", default=None, help="Optional remote API token (drv_...).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        from reviewer_core.cli.init_and_doctor import scaffold_repo_config

        try:
            init_res = scaffold_repo_config(Path(args.path), force=bool(args.force))
        except Exception as exc:
            print(f"deepreviewer init error: {exc}", file=sys.stderr)
            return 2
        print(
            f"DeepReviewer init ({init_res.primary_language} · sandbox={init_res.sandbox_image})"
        )
        for rel in init_res.created_files:
            print(f"  created: {rel}")
        for rel in init_res.skipped_files:
            print(f"  skipped: {rel} (exists; use --force to overwrite)")
        print("Next: run `deepreviewer review --local --no-llm` or `deepreviewer install-hooks`.")
        return 0
    if args.command == "doctor":
        from reviewer_core.cli.init_and_doctor import format_doctor_report, run_doctor

        report = run_doctor(
            Path(args.path),
            remote_url=args.url,
            api_token=args.token,
        )
        sys.stdout.write(format_doctor_report(report, as_json=bool(args.as_json)))
        return 0 if report.ok else 1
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
    if args.command == "mcp":
        from reviewer_core.cli.mcp_server import run_mcp_stdio_server

        return run_mcp_stdio_server(
            default_repo_path=args.path,
            remote_url=args.url,
            api_token=args.token,
        )
    if args.command == "install-hooks":
        from reviewer_core.cli.git_hooks import install_git_hook

        hook_res = install_git_hook(
            Path(args.path),
            hook_name=args.hook,
            fail_on=args.fail_on,
            preflight=bool(args.preflight),
        )
        preserved_msg = " (existing hook preserved)" if hook_res.preserved_existing else ""
        print(
            f"DeepReviewer {hook_res.hook_name} hook {hook_res.action} at {hook_res.hook_path}{preserved_msg}"
        )
        return 0
    if args.command == "uninstall-hooks":
        from reviewer_core.cli.git_hooks import uninstall_git_hook

        results = uninstall_git_hook(Path(args.path), hook_name=args.hook)
        for item in results:
            print(f"{item.hook_name}: {item.action} ({item.hook_path})")
        return 0
    if args.command == "eval":
        import httpx

        from reviewer_core.agent.golden_eval import (
            format_eval_report,
            run_local_golden_eval_file,
        )
        from reviewer_core.cli.mcp_server import resolve_remote_connection

        if args.dataset:
            try:
                summary = run_local_golden_eval_file(
                    Path(args.dataset).expanduser().resolve(),
                    checks_yaml_path=(
                        Path(args.checks_yaml).expanduser().resolve() if args.checks_yaml else None
                    ),
                )
            except Exception as exc:
                print(f"deepreviewer eval error: {exc}", file=sys.stderr)
                return 2
            sys.stdout.write(format_eval_report(summary, output_format=args.format))
            return 0
        if args.remote_repo_id:
            url, tok = resolve_remote_connection(args.url, args.token)
            if not url or not tok:
                print(
                    "deepreviewer eval error: set DEEPREVIEWER_URL and DEEPREVIEWER_API_TOKEN (or --url/--token).",
                    file=sys.stderr,
                )
                return 2
            checks_txt = (
                Path(args.checks_yaml).read_text(encoding="utf-8") if args.checks_yaml else None
            )
            try:
                resp = httpx.post(
                    f"{url}/api/repos/{args.remote_repo_id}/eval/run",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={"mode": args.mode, "checks_yaml": checks_txt},
                    timeout=60.0,
                )
                resp.raise_for_status()
                run_data = resp.json().get("run") or {}
            except Exception as exc:
                print(f"deepreviewer remote eval error: {exc}", file=sys.stderr)
                return 2
            sys.stdout.write(format_eval_report(run_data, output_format=args.format))
            return 0
        print(
            "deepreviewer eval error: provide either --dataset <file.json> or --remote-repo-id <repo_id>.",
            file=sys.stderr,
        )
        return 2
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
