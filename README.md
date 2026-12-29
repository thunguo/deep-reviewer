<div align="center">

# DeepReviewer

**Zero-Webhook, Self-Hosted AI PR Review Workbench with Authentic Identity**

[English](README.md) · [简体中文](README.zh-CN.md)

[![CI](https://img.shields.io/github/actions/workflow/status/thunguo/deep-reviewer/ci.yml?label=CI)](.github/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Multi-Arch GHCR](https://img.shields.io/badge/docker-amd64%20%7C%20arm64-2496ED.svg)](docker-compose.quickstart.yml)

</div>

---

**DeepReviewer** is an open-source, self-hosted AI code review workbench built for open-source maintainers and engineering teams who cannot (or refuse to) install third-party GitHub Apps, webhooks, or noisy review bots on their repositories.

Unlike SaaS bots that spam every PR under a fake bot account, DeepReviewer runs on your own infrastructure, polls GitHub silently with zero-quota ETag caching, inspects code inside isolated sandboxes (or read-only static mode), lets **you** curate every inline finding in a fast side-by-side Studio, and publishes **under your own GitHub identity** only when you click submit.

> **Battle-tested in production**: DeepReviewer powers continuous PR reviews for Apache Seata-Go at [seata.thunguo.space](https://seata.thunguo.space), with `packs/seata-go/` shipped as a flagship domain skill pack example.

---

## Why DeepReviewer?

| Pain Point with SaaS Review Bots | How DeepReviewer v1.3 Solves It |
| --- | --- |
| Requires org-admin GitHub App / Webhook installation (blocked in Apache, CNCF, enterprise orgs) | **Zero-Webhook First + Optional Live Webhook + Full GHES & Private Repo Support**: smart staggered ETag polling (`304 Not Modified` uses zero rate limit), ephemeral zero-leak Git header auth for private repos (PAT never written to `.git/config`), full GitHub Enterprise Server routing + custom `FORGE_CA_BUNDLE`, and optional per-repo live Webhook sync & budget-guarded draft auto-review. |
| Posts noisy bot comments that maintainers feel embarrassed to own | **Authentic Per-User Identity + 3-Layer Noise Suppression & Direct Thread Loop**: curate/edit AI findings inline, add manual line-anchored comments on the Diff, **reply to / AI-draft / Resolve GitHub review threads** under `@your-handle`, automatically suppress duplicate/prior-waived findings, and uncheck findings overlapping an existing GitHub review thread by default. |
| Fear of AI merging PRs, Fork PR config poisoning, or secret leaks | **Defense-in-Depth Zero-Trust Security**: `NoMergeGuardTransport` physically blocks all GitHub & GHES merges; `.deepreviewer/` and `AGENTS.md` are loaded **strictly from trusted `base_sha`** (blocking Fork PR command & prompt injection) with `<untrusted_pr_data>` fencing; **`detect-secrets` `$0` P0 secret leak scanner** catches & redacts leaked keys on added diff lines; Docker sandboxes support per-repo `none` air-gapped network mode + cloud metadata blackholing. |
| Generic shallow reviews that miss callers, tests, or large PR tails | **5-Language Official `tree-sitter` AST + Companion Test Map + `.deepreviewer/`**: extracts zero-cost enclosing functions/classes, cross-file `rg` callers, and **companion unit test coverage maps** across **Go, Python, TypeScript/JS, Rust, and Java**; synthesizes editable `pack.yaml` / `rubric.md` / `SKILL.md` (≤ \$0.30 cap, `.deepreviewer.zip` export) with in-app `AGENTS.md` memory editing. |
| Heavy custom Docker image setup & repo-specific conflict scripts | **3-Tier Adaptive Sandbox + 5-Language `$0` Pre-Flight & Universal Conflict Verifier**: custom image / `.devcontainer` → auto-detected official lightweight language image (`1536m` RAM / `1.5` CPU / `256` PIDs, configurable `bridge` or air-gapped `none`) → zero-Docker `readonly_no_sandbox` mode (supports private repos & GHES). |
| Hard to triage dozens of PRs or measure review ROI | **Power PR Triage + Batch Review + Exportable Analytics Dashboard**: multi-facet PR filtering (Conflict / CI Failing / Draft / Label / Author / Sort), Maintainer **Batch AI Review** (capped at 5 PRs, budget-guarded), and a zero-extra-dependency **Review Quality & Cost Analytics** dashboard with 1-click **Markdown & CSV export**. |
| Maintainers read in Chinese but maintain English global OSS repos | **100% Zero-CJK-Leak Bilingual Frontend + Backend Merge Gates**: full `zh-CN` / `en-US` UI enforced by CI (`check_i18n.py --strict-ui`) and `X-UI-Language` localized backend merge gates; internal AI PR digest follows your UI language while published GitHub comments strictly follow each repo's `review_language` (`auto` / `en` / `zh`). |

---

## 60-Second Solo Quickstart (Zero `.env`, Zero OAuth App, Zero Webhook)

```bash
# 1. Download the standalone Quickstart Compose file
curl -fsSLO https://raw.githubusercontent.com/thunguo/deep-reviewer/main/docker-compose.quickstart.yml

# 2. Start Postgres 16 + API + Worker + Web (single pre-built multi-arch image works on any host/domain)
docker compose -f docker-compose.quickstart.yml up -d

# 3. Read the one-time Setup Token printed on first boot
docker compose -f docker-compose.quickstart.yml logs api | grep -A3 "One-Time Setup Token"
```

Open **`http://localhost:3000`** in your browser and complete the 60-second Onboarding Wizard:
1. Paste the **One-Time Setup Token** and set your admin password.
2. Paste your **GitHub Personal Access Token** (`ghp_...` or fine-grained PAT; supports GitHub Enterprise Server too).
3. Pick one of the **7 LLM presets** (OpenAI, Anthropic, Gemini, DeepSeek, OpenRouter, Ollama, or Custom), choose `Economy` / `Balanced` / `Deep`, and test connectivity live.
4. Optionally add your first `owner/repo` — DeepReviewer syncs open PRs immediately with zero webhook configuration.

> **Need multi-user team / community access?** Switch to **Community Mode** anytime by configuring GitHub OAuth credentials. DeepReviewer automatically synchronizes real per-repository GitHub permissions (`admin` / `maintain` / `write` → Maintainer; `read` → Contributor with configurable daily self-review quotas).

---

## Repository-Native Customization (`.deepreviewer/` & `AGENTS.md`)

DeepReviewer resolves domain knowledge in strict priority order:

1. **Repository `.deepreviewer/`** (`pack.yaml`, `rubric.md`, `skills/*/SKILL.md`) committed inside the target repo
2. **AI Auto-Bootstrapped / UI-Edited Profile** (1-click scan from Settings → **AI Skill Profile** → export `.deepreviewer.zip`)
3. **Built-in Domain Packs** (e.g., [`packs/seata-go/`](packs/seata-go/) — flagship complex distributed-transaction example)
4. **Generic Multi-Language Pack** ([`packs/generic/`](packs/generic/))

Across **all** tiers, repository `AGENTS.md`, `CLAUDE.md`, and `.github/copilot-instructions.md` are automatically discovered and merged into reviewer context.

---

## High-Signal Outbound Notifications

Configure encrypted outbound channels in **Settings → Outbound High-Signal Notifications**:
- **Slack** (Block Kit), **Discord** (Embed), **Feishu / Lark** (Interactive Card + optional HMAC sign), **Telegram** (MarkdownV2), and **Generic JSON Webhook** (`X-DeepReviewer-Signature-256` HMAC).
- Strictly limited to 3 high-signal events (`review_draft_ready`, `patrol_summary`, `budget_alert`) with database-enforced idempotency and 1-click live test delivery.

---

## Architecture Overview

```text
apps/
  api/       FastAPI control plane (Setup, Solo/OAuth Auth, RBAC, PR Studio, Repo Profiles, Notifications, Webhooks)
  worker/    DBOS durable scheduler (Staggered ETag PR Poller, Daily Patrol, 48h Sandbox Reaper, Auto-Reviewer)
  web/       Next.js 15 + React 19 Workbench (Bilingual zh-CN/en-US, Dark/Light, Runtime Same-Origin /api/* Proxy)
packages/
  reviewer_core/  LangChain DeepAgents harness, 7-provider ModelRouter, BudgetGuard, ForgeProvider,
                  NoMergeGuardTransport, 3-Tier Adaptive Sandbox, RepoBootstrapWorkflow, Notifications
  pack_sdk/       Declarative Skill Pack loader, .deepreviewer/ + AGENTS.md discovery, static norm rules
packs/
  seata-go/       Flagship example pack (Apache Seata-Go AT/XA/TCC/Saga invariants & dual-toolchain gates)
  generic/        Universal multi-language fallback pack
```

---

## Local Development & Quality Gates

```bash
# Start PostgreSQL 16
docker compose -f infra/docker-compose.yml up -d postgres

# Backend setup & checks
uv sync
uv run alembic upgrade head
uv run ruff check packages apps tests scripts
uv run mypy packages apps
uv run pytest tests/ -q --ignore=tests/test_postgres_dbos_docker_e2e.py

# Frontend setup & checks
python3 scripts/check_i18n.py --strict-ui
cd apps/web && npm ci && npm run typecheck && npm run lint && npm run build
```

### Self-Hosted Operations CLI & Local Headless Review CLI (`deepreviewer`)

Run DeepReviewer directly in your terminal or CI with **zero Postgres and zero Docker** — reusing the exact same `.deepreviewer/`, `AGENTS.md`, `$0` `detect-secrets` scanner, 5-language `tree-sitter` AST + companion test coverage map, and 7 LLM provider presets:

```bash
# 1. Pre-commit / local working-tree $0 deterministic audit (exits 1 on P0 blockers)
uv run deepreviewer review --staged --no-llm

# 2. Compare branch against main with optional live LLM + SARIF 2.1.0 for GitHub Code Scanning
OPENAI_API_KEY=sk-... uv run deepreviewer review --base origin/main --format sarif --output deepreviewer.sarif

# 3. Run 5-language local compile/vet/lint pre-flight alongside review
uv run deepreviewer review --base origin/main --preflight --format markdown
```

See [`docs/github-actions-cli-sarif.yml`](docs/github-actions-cli-sarif.yml) for a ready-to-use GitHub Actions Code Scanning workflow.

```bash
# Reset forgotten Solo Quickstart admin password cleanly in PostgreSQL
docker compose -f docker-compose.quickstart.yml exec api uv run --no-sync python -m deepreviewer_api.cli reset-password

# Regenerate a one-time Setup Token for an incomplete Solo instance
docker compose -f docker-compose.quickstart.yml exec api uv run --no-sync python -m deepreviewer_api.cli regenerate-setup-token
```

For internal GitHub Enterprise Server instances using a private root CA, set `FORGE_CA_BUNDLE=/path/to/ca-bundle.pem` on the `api` and `worker` services — it is propagated automatically to both `httpx` and `GIT_SSL_CAINFO`.

---

## Security & Privacy Guarantees

- **AES-256-GCM Encryption at Rest**: Every GitHub PAT, OAuth token, LLM API key, notification webhook URL, and signing secret is encrypted before database persistence.
- **Physical No-Merge Guard**: `NoMergeGuardTransport` blocks `/repos/.../merge` and `/api/v3/repos/.../merge` across both GitHub.com and GHES for all AI/agent clients.
- **Zero-Secret Sandboxes**: Containerized sandboxes run with `cap_drop=ALL`, `no-new-privileges`, memory/CPU/PID quotas, and stripped secret env vars; no `docker.sock` is ever mounted into a PR sandbox.

## License

Apache License 2.0 — see [LICENSE](LICENSE).
