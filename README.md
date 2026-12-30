<div align="center">

# DeepReviewer

**Zero-Webhook, Self-Hosted AI PR & MR Review Workbench with Authentic Identity**

[English](README.md) · [简体中文](README.zh-CN.md)

[![CI](https://img.shields.io/github/actions/workflow/status/thunguo/deep-reviewer/ci.yml?label=CI)](.github/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Multi-Arch GHCR](https://img.shields.io/badge/docker-amd64%20%7C%20arm64-2496ED.svg)](docker-compose.quickstart.yml)
[![MCP Ready](https://img.shields.io/badge/MCP-Cursor%20%7C%20Claude%20Code%20%7C%20Antigravity-6366F1.svg)](#path-2--shift-left-local-cli-git-hooks--ide-mcp-bridge)

</div>

---

**DeepReviewer** is an open-source, self-hosted code review platform and shift-left auditing toolkit built for open-source maintainers and engineering teams who refuse to hand org-wide GitHub Apps, webhooks, or noisy bot accounts to third-party SaaS vendors.

Use DeepReviewer progressively — start with a **zero-server `$0` GitHub Action or GitLab CI job**, add **local Git pre-commit hooks and `deepreviewer mcp`** inside Cursor / Claude Code / Antigravity, or deploy the **60-second self-hosted Workbench** across **GitHub.com, GitHub Enterprise Server (GHES), GitLab.com, and self-hosted GitLab CE/EE**.

> **Battle-tested in production**: DeepReviewer powers continuous PR reviews for Apache Seata-Go at [seata.thunguo.space](https://seata.thunguo.space), with [`packs/seata-go/`](packs/seata-go/) shipped as a flagship domain expert pack.

---

## Why DeepReviewer v1.9?

| Pain Point with SaaS Review Bots | How DeepReviewer v1.8 Solves It |
| --- | --- |
| Requires org-admin GitHub App / Webhook installation (blocked in Apache, CNCF, enterprise orgs) | **Zero-Webhook First + Optional Live Webhooks (GitHub, GHES & GitLab CE/EE)**: staggered ETag polling (`304 Not Modified` consumes zero rate limit), ephemeral zero-leak Git header auth (`x-access-token:` for GitHub/GHES, `oauth2:` + `refs/merge-requests/<iid>/head` for GitLab), custom `FORGE_CA_BUNDLE`, and optional per-repo live webhooks. |
| Noisy bot comments maintainers feel embarrassed to own | **Authentic Per-User Identity + Keyboard-First Review Studio**: inspect full diffs side-by-side (`j`/`k` navigate, `a`/`w` triage, `c` comment, `?` shortcuts), edit AI drafts inline, reply/AI-draft/resolve threads, and publish **strictly under your own GitHub/GitLab account**. |
| LLM misses hard team rules or wastes tokens on trivial policy checks | **Declarative `$0` Policy Engine (`.deepreviewer/checks.yaml`)**: pure-Python, zero-shell-RCE rules (`added_line_regex`, `protected_paths`, `required_companion`, `forbidden_files`, `pr_size_limit`) enforced identically across Cloud, CLI, Git Hooks, IDE MCP, and CI — editable inside the Web UI & exported in `.deepreviewer.zip`. |
| Developers only discover issues after pushing a PR | **Shift-Left IDE & Git Hook Bridge (`deepreviewer mcp` + `install-hooks`)**: native stdio MCP Server exposes `.deepreviewer/` + `AGENTS.md` + `checks.yaml` rules, `$0` local audits, and remote PR findings (via scoped `drv_...` Personal API Tokens) straight into Cursor, Claude Code, Antigravity, and Windsurf. |
| Fear of AI merging PRs, Fork PR config poisoning, or credential leaks | **Defense-in-Depth Zero-Trust Security**: `NoMergeGuardTransport` physically blocks all GitHub/GHES/GitLab merges & protected-branch writes; `drv_...` API tokens are HTTP-`403` barred from forge writes; `.deepreviewer/` & `AGENTS.md` load **strictly from trusted `base_sha`**; `$0` `detect-secrets` catches & redacts leaked keys; append-only **Security Audit Log** tracks every sensitive action. |
| Single LLM provider outage or rate limit stalls reviews | **7 LLM Presets + Automatic Secondary Failover + Budget Guard**: native OpenAI, Anthropic, Gemini, DeepSeek, OpenRouter, Ollama, and Custom providers with `ResilientChatModel` secondary failover on 429/timeout/5xx, daily/monthly spend caps, incremental commit re-review, and exportable Analytics (Markdown & CSV). |
| Hard to operate long-term on self-hosted Postgres | **Production Ops Built-In**: idempotent `scripts/safe_migrate.py` (`deepreviewer db-migrate`) safely upgrades pre-Alembic legacy DBs without `DuplicateTable`, daily **Data Retention Pruner** cleans old traces/diffs while preserving findings & `AGENTS.md`, and 3-tier adaptive sandboxes support air-gapped `none` networking or Dockerless `readonly_no_sandbox`. |

---

## Three Ways to Adopt DeepReviewer

### Path 1 — Zero-Server CI (GitHub Action & GitLab CI)

Run `$0` deterministic policy checks (`.deepreviewer/checks.yaml` + `detect-secrets` + 5-language AST & companion test map) directly in CI with no server or database.

#### GitHub Actions ([`action.yml`](action.yml))

```yaml
name: DeepReviewer Audit
on:
  pull_request:
    types: [opened, synchronize, reopened]

permissions:
  contents: read
  security-events: write

jobs:
  audit:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - id: review
        uses: thunguo/deep-reviewer@dev
        with:
          mode: deterministic       # $0 static engine (or 'llm' with api-key + provider)
          fail-on: p0               # p0 | p1 | p2 | none
          sarif-file: deepreviewer.sarif

      - if: always() && steps.review.outputs.sarif-file != ''
        uses: github/codeql-action/upload-sarif@v3
        with:
          sarif_file: ${{ steps.review.outputs.sarif-file }}
```

#### GitLab CI Native Code Quality ([`templates/gitlab-ci-deepreviewer.yml`](templates/gitlab-ci-deepreviewer.yml))

```yaml
include:
  - remote: "https://raw.githubusercontent.com/thunguo/deep-reviewer/dev/templates/gitlab-ci-deepreviewer.yml"
```

Outputs standard GitLab Code Quality JSON (`--format gitlab-codequality`) so findings appear natively in GitLab Merge Request diffs.

---

### Path 2 — Shift-Left Local CLI, Git Hooks & IDE MCP Bridge

```bash
# 1. Auto-detect languages and scaffold `.deepreviewer/` (`pack.yaml`, `checks.yaml`, `rubric.md`)
uv run deepreviewer init

# 2. Verify toolchain, `.deepreviewer/` schema, hooks, and optional remote connectivity
uv run deepreviewer doctor

# 3. Install a non-destructive $0 pre-commit hook (preserves existing husky / custom hooks)
uv run deepreviewer install-hooks --hook pre-commit --fail-on p0

# 4. Run a local audit on staged changes or against main
uv run deepreviewer review --staged --no-llm
uv run deepreviewer review --base origin/main --format sarif --output deepreviewer.sarif
uv run deepreviewer review --base origin/main --format gitlab-codequality --output gl-code-quality-report.json

# 5. Remove only DeepReviewer's hook block anytime
uv run deepreviewer uninstall-hooks
```

#### IDE MCP Integration (Cursor / Claude Code / Antigravity / Windsurf)

Works **zero-config locally** (`get_repo_rules`, `review_local_changes`) and optionally connects to your self-hosted DeepReviewer workbench (`list_remote_prs`, `get_pr_findings`, `trigger_remote_review`, `submit_finding_feedback`) using a scoped `drv_...` Personal API Token generated in **Settings → Sandboxes & Security**:

```json
{
  "mcpServers": {
    "deepreviewer": {
      "command": "deepreviewer",
      "args": ["mcp"],
      "env": {
        "DEEPREVIEWER_URL": "https://your-workbench.example.com",
        "DEEPREVIEWER_API_TOKEN": "drv_your_personal_api_token"
      }
    }
  }
}
```

---

### Path 3 — 60-Second Self-Hosted Workbench (Zero `.env`, Zero OAuth App, Zero Webhook)

```bash
# 1. Download the standalone Quickstart Compose file
curl -fsSLO https://raw.githubusercontent.com/thunguo/deep-reviewer/dev/docker-compose.quickstart.yml

# 2. Start Postgres 16 + API + Worker + Web (multi-arch amd64/arm64, runtime /api/* proxy)
docker compose -f docker-compose.quickstart.yml up -d

# 3. Read the one-time Setup Token printed on first boot
docker compose -f docker-compose.quickstart.yml logs api | grep -A3 "One-Time Setup Token"
```

Open **`http://localhost:3000`** and complete the 4-step Onboarding Stepper:
1. Paste the **One-Time Setup Token** and set your admin password.
2. Bind your **GitHub PAT** or **GitLab PAT** (supports GitHub.com, GHES, GitLab.com, and self-hosted GitLab CE/EE).
3. Choose from **7 LLM presets** (plus optional Secondary Failover provider) and test connectivity live.
4. Add your first repository — DeepReviewer syncs open PRs/MRs immediately with zero webhook configuration.

> **Upgrading to Community / Team Mode**: Configure **GitHub OAuth**, **GitLab OAuth2** (`GITLAB_OAUTH_CLIENT_ID` / `GITLAB_OAUTH_CLIENT_SECRET`), or **Generic OIDC SSO** (`OIDC_ISSUER_URL` / `OIDC_CLIENT_ID` / `OIDC_ADMIN_GROUPS` / `OIDC_MAINTAINER_GROUPS` for Keycloak, Okta, Authentik, Authelia) anytime to enable multi-user login with PKCE, JWKS cryptographic verification, automatic forge permission sync, and OIDC group-to-role mapping.

---

## Repository-Native Rules (`.deepreviewer/` & `AGENTS.md`)

DeepReviewer loads domain rules strictly from trusted `base_sha` in priority order:

1. **`.deepreviewer/` inside the repository** (`pack.yaml`, `rubric.md`, `checks.yaml`, `skills/*/SKILL.md`)
2. **AI Auto-Bootstrapped / Web-Edited Profile** (Rules & Memory workspace → **AI Skill Profile** → export `.deepreviewer.zip`)
3. **Built-in Domain Packs** (e.g. [`packs/seata-go/`](packs/seata-go/))
4. **Generic Multi-Language Pack** ([`packs/generic/`](packs/generic/))

### Example `.deepreviewer/checks.yaml` (`$0`, Zero-Shell, 5-Surface Identical)

```yaml
version: 1
checks:
  - id: no-debug-print
    type: added_line_regex
    severity: P1
    paths: ["src/**/*.py", "pkg/**/*.go"]
    exclude_paths: ["tests/**", "**/*_test.go"]
    pattern: "\\b(fmt\\.Println|print\\()"
    title: "Avoid stdout debug print statements in production code"
    message: "Use the structured logger instead of raw stdout print calls."

  - id: guard-migrations
    type: protected_paths
    severity: P1
    paths: ["**/migrations/**", "**/alembic/versions/**"]
    title: "Database migration modified — verify zero-downtime compatibility"

  - id: api-requires-tests
    type: required_companion
    severity: P1
    when_paths: ["apps/api/**/routes/*.py"]
    require_paths: ["tests/**"]
    title: "API route changed without accompanying test updates"

  - id: block-private-keys
    type: forbidden_files
    severity: P0
    paths: ["**/*.pem", "**/*.key", "**/.env.production"]
    title: "Forbidden secret or frozen file committed"

  - id: pr-size-guard
    type: pr_size_limit
    severity: P2
    max_files: 40
    max_added_lines: 1200
    exclude_paths: ["**/uv.lock", "**/package-lock.json"]
    title: "Large PR exceeds recommended review size"
```

---

## Architecture Overview

```text
action.yml               Reusable Composite GitHub Action ($0 deterministic or BYOK LLM + SARIF)
templates/               GitLab CI native Code Quality template (gitlab-ci-deepreviewer.yml)
apps/
  api/                   FastAPI control plane (Setup, Solo/OAuth/drv_ Auth, RBAC, PR Studio, Profiles, AuditLog, Webhooks)
  worker/                DBOS durable scheduler (Staggered Poller, Daily Patrol, 48h Sandbox Reaper, Data Retention Pruner, Auto-Reviewer)
  web/                   Next.js 15 + React 19 Workbench (Real-path routing, Bilingual zh-CN/en-US, Dark/Light, Keyboard Studio)
packages/
  reviewer_core/         DeepAgents harness, ResilientChatModel failover, GitHub/GHES + GitLab providers, NoMergeGuardTransport,
                         3-Tier Adaptive Sandbox, Local CLI, Dual-Mode MCP Server, Non-Destructive Git Hooks, Safe Migrate
  pack_sdk/              Skill Pack loader, .deepreviewer/checks.yaml $0 policy engine, detect-secrets scanner, AGENTS.md discovery
packs/
  seata-go/              Flagship example pack (Apache Seata-Go AT/XA/TCC/Saga invariants & dual-toolchain gates)
  generic/               Universal multi-language fallback pack
```

---

## Local Development, Safe Migrations & Quality Gates

```bash
# Start PostgreSQL 16
docker compose -f infra/docker-compose.yml up -d postgres

# Backend setup, idempotent safe migration (auto-stamps pre-Alembic legacy DBs), and gates
uv sync
uv run deepreviewer db-migrate
uv run ruff check packages apps tests
uv run mypy packages apps
uv run pytest tests/ -q --ignore=tests/test_postgres_dbos_docker_e2e.py

# Frontend strict bilingual i18n check (0 raw CJK) + production build
python3 scripts/check_i18n.py --strict-ui
cd apps/web && npm ci && npm run typecheck && npm run lint && npm run build
```

Operations helpers:
```bash
# Reset forgotten Solo admin password
docker compose -f docker-compose.quickstart.yml exec api uv run --no-sync python -m deepreviewer_api.cli reset-password

# Regenerate a one-time Setup Token
docker compose -f docker-compose.quickstart.yml exec api uv run --no-sync python -m deepreviewer_api.cli regenerate-setup-token
```

For internal GHES or self-hosted GitLab instances using a private root CA, set `FORGE_CA_BUNDLE=/path/to/ca-bundle.pem` on `api` and `worker` — automatically propagated to both `httpx` and `GIT_SSL_CAINFO`.

---

## Security & Privacy Guarantees

- **AES-256-GCM Encryption at Rest**: Every GitHub/GitLab PAT, OAuth token, LLM API key (primary + fallback), notification webhook URL, and signing secret is encrypted before database persistence; Personal API Tokens (`drv_...`) store **only SHA-256 hashes**.
- **Physical No-Merge Guard**: `NoMergeGuardTransport` blocks GitHub/GHES `/repos/.../merge`, GitLab `/api/v4/projects/.../merge_requests/<iid>/merge` & `/repository/commits`, and GraphQL merge mutations for all AI/agent clients.
- **Zero-Trust API Token Isolation**: `drv_...` tokens can read PR findings, trigger reviews, and update finding status in DeepReviewer, but receive HTTP `403` on every human-only forge write (publish, approve, merge, branch push) and token management endpoint.
- **Zero-Secret Sandboxes**: Containerized sandboxes run with `cap_drop=ALL`, `no-new-privileges`, memory/CPU/PID quotas, optional `none` air-gapped networking, and stripped secret env vars; no `docker.sock` is ever mounted into a PR sandbox.

## License

Apache License 2.0 — see [LICENSE](LICENSE).
