# DeepReviewer — Cloud Multi-Tenant AI Code Review Platform (Apache Seata-Go Flagship Edition)

DeepReviewer is a production-grade, multi-tenant cloud AI Code Review platform built on **LangChain DeepAgents (`>=0.7.56`)**, **LangGraph (`AsyncPostgresSaver` + `AsyncPostgresStore`)**, **DBOS (`dbos-transact-py`)**, **PostgreSQL 16**, **FastAPI**, and **Next.js + `@git-diff-view/react`**.

It supports onboarding **any GitHub repository** via pluggable Domain Skill Packs (`packs/generic/`), and ships with **`packs/seata-go/`** as its built-in **Chief Distributed Transaction Infrastructure Expert** for `apache/incubator-seata-go` and `apache/incubator-seata-go-samples`.

## Core Capabilities

- **Zero-Trust 4-Layer No-Merge Guardrail**:
  - Users sign in via **GitHub OAuth App** (compatible with `apache/*` ASF repos without org-level GitHub App installation); tokens are encrypted at rest with **AES-256-GCM** (per-tenant AAD).
  - Sandbox containers receive **zero GitHub tokens and zero `docker.sock` mounts**.
  - Agent tool surfaces contain **zero merge tools**.
  - `NoMergeGuardTransport` (`httpx.AsyncBaseTransport`) unconditionally blocks REST PR merge, branch merge, protected-branch ref mutations, and GraphQL `mergePullRequest` / `enablePullRequestAutoMerge`.
  - Reviews emit a **6-Dimension Merge Readiness Verdict** displayed in the Web Workbench; comments and verified `git apply` conflict patches are published to GitHub only after reviewer preview & confirmation.
- **DeepAgents + Native `sub2api` Gateway Integration**:
  - `ModelRouterFactory` routes `claude-*`, `gpt-*`, and `gemini-*` through your self-hosted `sub2api` gateway using each provider's **native LangChain client**, preserving `AnthropicPromptCachingMiddleware` & Claude `HarnessProfile`.
  - Orchestrates 4 isolated `SubAgent`s (`norms-and-static-auditor`, `tx-invariant-reviewer`, `e2e-and-chaos-engineer`, `ci-and-conflict-specialist`), progressive-disclosure `SKILL.md`s, `/memories/AGENTS.md` false-positive self-learning, and `RubricMiddleware` anti-slop grading.
- **Isolated PR Workspaces with Suspend / Reactivate / 48h & Merge Auto-Destroy**:
  - Syncs latest base branch from a shared bare mirror before every review -> creates an isolated `git worktree` -> trial-merges PR head onto latest base.
  - Default **`DockerIsolatedPodRuntime`** gives each PR a private `127.0.0.1` Pod network (`--network=container:<pause>`) so parallel PRs run `seata-server:8091` + `mysql:3306` E2E sidecars with zero port collisions and zero `docker.sock` exposure (`Alibaba OpenSandbox` & Linux `Sysbox` supported via `WorkspaceRuntime`).
  - Immediately **suspends** after review (destroys heavy sidecars + stops container -> 0 CPU/RAM, starts **48h TTL**), **warm-reactivates** on manual Re-Review (resetting 48h TTL), and **auto-destroys** on PR Merge webhook or 48h TTL expiry.
- **Apache Seata-Go Flagship Expert Pack (`packs/seata-go/`)**:
  - 8 progressive-disclosure `SKILL.md` modules covering 15 real Seata-Go distributed transaction invariants (AT/XA/TCC/Saga/Getty/Java TC v1 wire protocol/AI Go 1.20 pitfalls).
  - Exact parity with all 13 CI workflows: frozen `changes/` policy, bilingual ```` ```release-note ```` validation, `[WIP]` blocker, ASF `SlashAsterisk` license headers + Go-BSD exceptions, Go `1.20.14` + `riscv64` build checks, and 5 E2E sidecar topologies (`seata-at-mysql`, `seata-at-postgres`, `seata-xa-dual-mysql`, `seata-tcc-fence`, `seata-saga-e2e`).

## Quick Start

```bash
# 1. Configure environment
cp .env.example .env

# 2. Start PostgreSQL (+ optional Langfuse with --profile observability)
docker compose -f infra/docker-compose.yml up -d postgres

# 3. Install Python workspace & run Alembic migrations
uv sync --python 3.12
uv run alembic upgrade head

# 4. Run Backend API & DBOS Worker
uv run uvicorn deepreviewer_api.main:app --host 0.0.0.0 --port 8000
uv run python -m deepreviewer_worker.main

# 5. Run Web Workbench
cd apps/web && npm install && npm run dev
```

Open `http://localhost:3000` and click **本地开发者一键登录** (or configure `GITHUB_OAUTH_CLIENT_ID`/`SECRET` for live GitHub OAuth).

## Verification & Testing

```bash
uv run ruff check packages apps tests
uv run mypy packages/pack_sdk/src packages/reviewer_core/src apps/api/src apps/worker/src
uv run pytest
cd apps/web && npm run typecheck && npm run lint && npm run build
```

See [DESIGN.md](./DESIGN.md) for the full architecture specification and [VERIFICATION_REPORT.md](./VERIFICATION_REPORT.md) for executed end-to-end verification evidence.
