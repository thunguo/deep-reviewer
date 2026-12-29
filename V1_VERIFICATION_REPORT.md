# DeepReviewer v1.0 — Final Verification Report

> **Branch**: `dev` (branched from `main` @ `391e19a`; `main` remains 100% untouched for live `seata.thunguo.space` stability)
> **Commit Identity**: `ThunGuo <tew@apache.org>` (verified on every commit)
> **Date**: 2026-12-29
> **Result**: **ALL 4 PHASES & ALL HARD QUALITY GATES PASSED**

---

## 1. Milestone Commit Log (`main..dev`)

| Phase | Commit SHA | Author | Summary |
| --- | --- | --- | --- |
| **Base (`main`)** | `391e19a` | `ThunGuo <tew@apache.org>` | Production baseline (`seata.thunguo.space` untouched) |
| **Phase 1** | `49e5dc4` | `ThunGuo <tew@apache.org>` | OSS core generalization, Alembic `0002`, Solo/Community dual-mode auth, 7 LLM provider presets + 3 tiers + budget guardrails, `ForgeProvider` (GHES + `NoMergeGuardTransport`), per-repo GitHub RBAC sync + contributor quota, frontend Seata de-hardcoding |
| **Phase 2** | `c7ba9d9` | `ThunGuo <tew@apache.org>` | `.deepreviewer/` + `AGENTS.md` priority loading (`repo_config > bootstrapped > builtin_pack > generic`), `RepoBootstrapWorkflow` (≤ \$0.30 cap) + in-app Markdown editor + `.deepreviewer.zip` export, declarative `PatrolService` norms, 3-tier adaptive sandbox + `ReadonlyNoSandboxBackend` |
| **Phase 3** | `f55370b` | `ThunGuo <tew@apache.org>` | Full bilingual `zh-CN` / `en-US` UI + `scripts/check_i18n.py` symmetry gate (143 keys), reading digest vs. GitHub publish language decoupling + explicit publish language badge, 5 outbound notification formatters (Slack/Discord/Feishu/Telegram/JSON HMAC) + idempotent delivery + 1-click test, optional per-repo Webhook toggle & HMAC verification |
| **Phase 4** | `49cb725` | `ThunGuo <tew@apache.org>` | Runtime same-origin `/api/[...path]` reverse proxy (`API_INTERNAL_URL`), Next.js `output: "standalone"` image, `infra/entrypoint-api.sh` (auto Alembic migration + persisted `0600` AES-256-GCM secrets), `docker-compose.quickstart.yml`, `.github/workflows/release-images.yml` (`amd64/arm64` GHCR), updated `ci.yml`, bilingual `README.md` + `README.zh-CN.md` |

---

## 2. Hard Quality Gate Results

| Gate Command | Result | Details |
| --- | --- | --- |
| `python3 scripts/check_i18n.py` | **PASSED** | 143 keys verified across `zh-CN.ts` and `en-US.ts` (100% key & `{placeholder}` symmetry, zero empty values) |
| `uv run ruff check packages apps tests scripts` | **PASSED** | 0 errors, 0 warnings |
| `uv run mypy packages apps` | **PASSED** | 70 source files checked, 0 issues |
| `uv run pytest tests/ -q --ignore=tests/test_postgres_dbos_docker_e2e.py` | **PASSED (61/61)** | 46 original tests + 15 new v1.0 tests (`test_v1_phase1_core.py`: 7, `test_v1_phase2_bootstrap_sandbox.py`: 4, `test_v1_phase3_i18n_notifications.py`: 4) |
| `cd apps/web && npm run typecheck` | **PASSED** | `tsc --noEmit` — 0 errors |
| `cd apps/web && npm run lint` | **PASSED** | `eslint . --max-warnings=0` — 0 errors, 0 warnings |
| `cd apps/web && npm run build` | **PASSED** | Next.js 15.5.31 standalone build + dynamic `/api/[...path]` route (120 B) + `/icon.svg` |
| `docker compose -f docker-compose.quickstart.yml config --quiet` | **PASSED** | Valid YAML & service graph; `.github/workflows/*.yml` validated cleanly |

---

## 3. Live End-to-End & Real-Container Verification

### 3.1 Real 4-Container `docker-compose.quickstart.yml` Cold-Start Test (Zero `.env`)
Executed cleanly against an isolated Compose project (`deepreviewer-qs-test`) on port `3099` with **no `.env` file**:
- **Cold-Start Readiness**: All 4 containers (`postgres:16-alpine`, `api`, `worker`, `web`) reached healthy & serving state in **~19–25 seconds** (well within the 60-second target).
- **Auto-Migration**: `alembic current` inside the `api` container confirmed automatic upgrade to `0002_oss_v1_generalization (head)` with zero manual steps.
- **Auto-Persisted Encryption Keys**: Verified `/app/.data/.instance_secrets` auto-generated with `0600` (`-rw-------`) permissions and shared cleanly between `api` and `worker`.
- **One-Time Setup Token**: Verified `dr_setup_...` printed in `api` startup logs AND `GET http://127.0.0.1:3099/api/setup/status` (proxied through the Web container's runtime `/api/*` route) returned:
  ```json
  {"deployment_mode":"solo","onboarding_completed":false,"requires_setup_token":true,"github_oauth_configured":false,"enable_dev_auth":false,"has_llm_key":false,"has_repo":false,"default_ui_language":"auto","version":"1.0.0"}
  ```
- **Real Bugs Caught & Fixed During Cold-Start Testing**:
  1. `uv run` inside containers previously attempted to sync dev dependencies on startup; fixed to `uv run --no-sync` in `infra/entrypoint-api.sh`, `infra/Dockerfile.backend`, and `docker-compose.quickstart.yml` for fast, air-gap-safe container boots.
  2. When Alembic `0002` pre-inserted an empty `InstanceConfig(id='default')` row on a fresh DB, `ensure_instance_config` skipped generating `setup_token_hash`; fixed in `apps/api/src/deepreviewer_api/routes/setup.py` and re-verified 100% green.
  3. Added `.dockerignore` (shrinking Docker build context from 1.65 GB to 3.77 KB) and switched `apps/web` to Next.js `output: "standalone"` (~3x smaller production image).

### 3.2 Real Browser (Headless Google Chrome via Playwright) Visual Audit
Audited 8 full views across **Dark / Light × `zh-CN` / `en-US`** on live PostgreSQL 16 + FastAPI + Next.js production server (serving two independent ports `3011` and `3012` from the exact same `next build` via runtime `API_INTERNAL_URL`):
- **Solo Onboarding Wizard**: Dark `zh-CN` (`01_onboarding_dark_zh.png`) and Light `en-US` (`02_onboarding_light_en.png`) — 7 LLM presets, 3 cost tiers, Zero-Trust shield footer, zero overflow.
- **Login Screen**: Light `en-US` (`03_login_light_en.png`) — clean centered layout, `Sign In with GitHub`, `中文` & Moon toggles.
- **PR Directory & Review Studio**: Dark `zh-CN` (`04_prs_dark_zh.png`, `05_studio_dark_zh.png`) and Light `en-US` Diff (`06_studio_diff_light_en.png`) — internal AI digest, inline findings, and explicit **Publish Language Badge** (`将发布英文评论 (EN)` / `Publishing in English (EN)`) beside the GitHub publish button.
- **Settings Console & AI Skill Profile Editor**: Dark `zh-CN` (`07_settings_dark_zh.png`) and Light `en-US` (`08_profile_editor_light_en.png`) — 7 presets, 3 tiers, daily/monthly USD budget guardrails, contributor quota, per-repo review language/sandbox/webhook controls, outbound notifications panel, and AI Auto-Bootstrap + `.deepreviewer.zip` export modal.
- **Runtime Hygiene**: **0 console errors**, **0 uncaught page errors**, **0 HTTP 5xx responses** across all flows.
- **Visual Polish Fixed From Screenshot Inspection**:
  1. Fixed right-edge clipping of the verdict banner action bar in `ReviewStudio.tsx` by converting the card to `flex-col` with a dedicated wrapped button row.
  2. Added `apps/web/src/app/icon.svg` to eliminate browser `/favicon.ico` 404 logs.
  3. Completed full `en-US` localization on `OnboardingWizard.tsx`, `LoginScreen.tsx`, `SettingsConsole.tsx`, and `RepoProfileEditor.tsx`.

---

## 4. Backward Compatibility & `seata.thunguo.space` Production Upgrade Checklist

Verified via `tests/test_v1_phase1_core.py::test_alembic_0002_upgrade_downgrade_and_seata_prod_backfill` on a simulated `seata.thunguo.space` database containing pre-existing users, repositories, and review runs:
- Alembic `0002_oss_v1_generalization` runs **zero-downtime additive DDL** (`ADD COLUMN`, 4 new tables), automatically backfills `InstanceConfig(deployment_mode='community', onboarding_completed=True)` so production users NEVER see the Solo Onboarding Wizard, and cleanly supports `alembic downgrade -1`.
- Legacy `SUB2API_BASE_URL` / `SUB2API_API_KEY` environment variables remain 100% compatible via Pydantic `AliasChoices("LLM_BASE_URL", "SUB2API_BASE_URL")` and `AliasChoices("LLM_API_KEY", "SUB2API_API_KEY")`.
- `packs/seata-go/` remains intact as the built-in flagship complex domain skill pack.
- `NoMergeGuardTransport` physical no-merge enforcement is preserved and strengthened to also cover GHES `/api/v3/repos/.../merge` endpoints.

### Recommended `seata.thunguo.space` Rollout Steps (When Ready to Merge `dev` → `main`)
1. Open a PR from `dev` → `main` on GitHub and confirm the updated `ci.yml` workflow passes all 4 jobs (`backend-quality` with ruff+mypy+pytest, `web-quality` with `check_i18n.py`+typecheck+lint+build, and `packs_infra`).
2. Take a quick PostgreSQL logical backup on the production server:
   ```bash
   pg_dump -U deepreviewer deepreviewer > /tmp/deepreviewer_pre_v1_$(date +%F).sql
   ```
3. Pull `main` and run `uv run alembic upgrade head` — verify `instance_configs` row has `deployment_mode = 'community'` and `onboarding_completed = true`.
4. Rebuild/restart API, Worker, and Web services (existing `.env` with `SUB2API_*` and `GITHUB_OAUTH_*` requires **zero mandatory changes**).
5. Verify `https://seata.thunguo.space/api/health` (`"status": "ok"`, `"zero_trust_no_merge": true`) and `https://seata.thunguo.space/api/setup/status` (`"deployment_mode": "community"`, `"onboarding_completed": true`).
6. Tag `v1.0.0` (`git tag v1.0.0 && git push origin v1.0.0`) to trigger `.github/workflows/release-images.yml` and publish `linux/amd64,linux/arm64` images to GHCR (`ghcr.io/thunguo/deep-reviewer-{api,worker,web}:latest` and `:1.0.0`).

---

## 5. DeepReviewer v1.1 Verification Addendum (`bea6735..dev`)

Following the `/grill-me` capability audit, 6 targeted product & engineering upgrades were completed on `dev` (`main` remains untouched at `391e19a`):

### 5.1 v1.1 Milestone Commits
- **M1 (`8d8b86a`, `ThunGuo <tew@apache.org>`)**: Private repo zero-leak ephemeral Git HTTP header auth (`-c http.extraHeader=AUTHORIZATION: basic <b64>` + log redaction, zero `.git/config` credential persistence), full GHES routing across API/Poller/CI/OAuth (`derive_forge_oauth_urls`, `derive_forge_graphql_url`, `is_live_forge_pr_url`), and optional `FORGE_CA_BUNDLE` TLS CA propagation (`httpx` + `GIT_SSL_CAINFO`).
- **M2 (`3fa5f19`, `ThunGuo <tew@apache.org>`)**: 5-language `$0` deterministic sandbox pre-flight (`Go` / `Python` in-memory `compile` / `TypeScript` / `Rust` / `Java` + `pack.yaml` `preflight_commands`), universal cross-language risk tiering & large-PR priority ranker/overflow chunker (`rank_and_chunk_large_diff`), `deep_reviewer.py` EN/ZH user prompt language alignment, DB stale-run recovery (`recover_stale_review_runs`) + PostgreSQL advisory lock concurrency guard, Solo ops CLI (`deepreviewer_api.cli reset-password` / `regenerate-setup-token`), and `GET/PUT /api/repos/{repo_id}/memory`.
- **M3 (`07bce93`, `ThunGuo <tew@apache.org>`)**: Maintainer interactive review upgrades (`PATCH /api/prs/{pr_id}/findings/{finding_id}` inline finding editor + `POST /api/prs/{pr_id}/findings` manual human inline diff comments bundled atomically into one GitHub Review), `RepoProfileEditor` **Learned Memory (`AGENTS.md`)** tab, universalized & bilingualized `format.ts` (zero Seata/Go1.20/ASF bias), 100% zero-CJK-leak bilingual refactor across all 19 frontend components, and upgraded `scripts/check_i18n.py --strict-ui` CI hard gate.

### 5.2 v1.1 Hard Quality Gate & Live Visual Audit Results
- `python3 scripts/check_i18n.py --strict-ui`: **PASSED** — **719 symmetric keys** across `zh-CN.ts` and `en-US.ts`, **0 raw CJK literals** across all frontend components, `format.ts`, and `api.ts`.
- `uv run ruff check packages apps tests scripts`: **PASSED (0 issues)**.
- `uv run mypy packages apps`: **PASSED (72 source files, 0 issues)**.
- `uv run pytest tests/ -q --ignore=tests/test_postgres_dbos_docker_e2e.py`: **PASSED (68/68)** — including 7 new v1.1 integration & unit tests (`test_v1_1_private_repo_ghes.py`: 3, `test_v1_1_multilang_ops.py`: 3, `test_v1_1_interactive_findings.py`: 1).
- `cd apps/web && npm run typecheck && npm run lint && npm run build`: **PASSED (0 TS errors, 0 ESLint warnings, Next.js 15.5.31 production build succeeded)**.
- **Live Playwright Audit (Headless Chrome against real Postgres 16 + FastAPI + Next.js on `127.0.0.1:3013`)**:
  - Verified 6 live views (`v1_1_01_prs_dark_en.png`, `v1_1_02_studio_edit_light_en.png`, `v1_1_03_diff_manual_dark_en.png`, `v1_1_04_settings_light_en.png`, `v1_1_05_memory_tab_light_en.png`, `v1_1_06_studio_dark_zh.png`), confirming **0 console errors**, **0 page errors**, **0 HTTP 5xx**, and **0 CJK leaks** across all English UI chrome (`totalLeaks: 0`), with Finding inline editing, Manual Diff Comment creation, and the Learned Memory (`AGENTS.md`) tab verified end-to-end.

---

## 6. DeepReviewer v1.2 Verification Addendum (`33d4348..dev`)

Following the second `/grill-me` architecture deep-dive, four additional milestones were completed on `dev` (`main` remains 100% untouched at `391e19a`):

### 6.1 v1.2 Milestone Commits
- **M1 (`c91b134`, `ThunGuo <tew@apache.org>`)**: Universal multi-language & private/GHES conflict resolver (`conflict_resolver.py` de-hardcoded from Seata/Docker/github.com, wired to ephemeral zero-leak Git header auth + `FORGE_CA_BUNDLE` + 5-language pre-flight & safe `readonly_no_sandbox` degradation); live per-repo Webhook PR sync + budget-guarded draft auto-review + close/merge state reconciliation (`webhooks.py`); and `X-UI-Language` bilingual backend merge gates & reasons (`prs.py` + `api.ts` + `WorkbenchApp.tsx`).
- **M2 (`c6b7117`, `ThunGuo <tew@apache.org>`)**: Official 5-language `tree-sitter-*` (`go`, `python`, `typescript`/`tsx`, `rust`, `java`) AST symbol extractor (`github_gateway/ast_symbols.py`) wired into `review_planner.py`'s `build_pr_context_bundle()`, bringing zero-cost enclosing functions/classes + cross-file `rg` callers to all 5 languages.
- **M3 (`68adfa2`, `ThunGuo <tew@apache.org>`)**: GitHub Review Thread GraphQL mutations (`reply_to_github_review_thread`, `set_github_review_thread_resolved`), PR thread API routes (`reply`, `resolve`, `draft-reply` — AI drafts populate editor only and never auto-post), Maintainer/Admin **Analytics** API (`GET /api/analytics/summary`, zero extra DB tables), inline thread Reply / AI Draft Reply / Resolve UI in `PRTimelinePanel.tsx`, and zero-extra-dependency native SVG + Tailwind `AnalyticsDashboard.tsx` (with Rule Signal Leaderboard & per-repo spend).
- **M4 (Final Polish, Hardening & Docs)**: Full-width Analytics SVG aspect ratio & unique y-axis ticks, `git_worktree.py` proxy env passthrough + `timeout=180` + `GIT_HTTP_LOW_SPEED_*` abort + `TimeoutExpired` credential redaction, offline-safe `test_community_rbac_and_pr_gates.py`, and updated `README.md` / `README.zh-CN.md` / `V1_VERIFICATION_REPORT.md`.

### 6.2 v1.2 Hard Quality Gate & Live Visual Audit Results
- `python3 scripts/check_i18n.py --strict-ui`: **PASSED** — **773 symmetric keys** across `zh-CN.ts` and `en-US.ts`, **0 raw CJK literals** across all frontend components, `format.ts`, and `api.ts`.
- `uv run ruff check packages apps tests scripts`: **PASSED (0 issues)**.
- `uv run mypy packages apps`: **PASSED (74 source files, 0 issues)**.
- `uv run pytest tests/ -q --ignore=tests/test_postgres_dbos_docker_e2e.py`: **PASSED (73/73)** — including 5 new v1.2 test suites (`test_v1_2_hardening_and_i18n_gates.py`: 2, `test_v1_2_multilang_ast.py`: 2, `test_v1_2_threads_and_analytics.py`: 1).
- `cd apps/web && npm run typecheck && npm run lint && npm run build`: **PASSED (0 TS errors, 0 ESLint warnings, Next.js 15.5.31 production build succeeded)**.
- **Live Playwright Audit (Headless Chrome against real Postgres 16 + FastAPI + Next.js on `127.0.0.1:3014`)**:
  - Verified 6 live views (`v1_2_01_merge_gates_light_en.png`, `v1_2_02_timeline_threads_dark_en.png`, `v1_2_03_analytics_dark_en.png`, `v1_2_04_analytics_light_en.png`, `v1_2_05_analytics_dark_zh.png`, `v1_2_06_analytics_rules_dark_en.png`):
    - English `Merge (3/6)` popover renders **100% pure English (0 Chinese characters)** via live `X-UI-Language` header localization.
    - Timeline inline Review Thread displays `Resolve Thread`, `Reply`, and `AI Draft Reply` controls cleanly in Dark mode.
    - Analytics dashboard renders KPI cards, full-width dual-axis SVG chart, Merge Verdict Distribution, Severity & Human Collaboration, Rule Signal Leaderboard, and By Repository table cleanly across Dark/Light × EN/ZH with **0 console errors**, **0 page errors**, **0 HTTP 5xx**, and **0 CJK leaks**.

---

## 7. DeepReviewer v1.3 Verification Addendum (`7557d5f..dev`)

Following the third `/grill-me` security, accuracy, and maintainer-workflow deep-dive, four milestones were completed and verified on `dev` (`main` remains 100% untouched at `391e19a`):

### 7.1 v1.3 Milestone Commits
- **M1 (`ed35eae`, `ThunGuo <tew@apache.org>`)**: Zero-trust defense-in-depth — trusted `base_sha`-only `.deepreviewer/` & `AGENTS.md`/`CLAUDE.md` extraction via `export_trusted_base_config` (blocks Fork PR `preflight_commands` & prompt injection) + `detect_untrusted_config_modifications` security trace event; `<untrusted_pr_data>` prompt fencing with closing-tag breakout neutralization; global + per-repo `sandbox_network_mode` (`bridge` with cloud metadata blackhole vs air-gapped `none`) + zero-downtime Alembic `0003_v1_3_sandbox_network_mode`.
- **M2 (`67b642a`, `ThunGuo <tew@apache.org>`)**: Zero-cost deterministic Secret & Credential Leak Scanner (`pack_sdk/secret_scanner.py`) built on Yelp's `detect-secrets==1.5.0` (Apache-2.0) + modern AI key prefixes (`sk-ant-`, `AIza`, `github_pat_`), scanning only added `+` diff lines, skipping test fixtures/placeholders/`pack.yaml` `secret_allowlist_paths`, strictly redacting every match before DB/Trace/GitHub output, emitting hard P0 `SEC-SECRET-001`.
- **M3 (`4345c42`, `ThunGuo <tew@apache.org>`)**: 5-language `$0` companion unit test file discovery (`discover_companion_tests` in `review_planner.py` covering Go, Python, TypeScript/JS, Rust inline `#[cfg(test)]`, and Java) + 3-layer deterministic finding deduplication (`finding_dedup.py`: static-vs-LLM dedup, prior `FALSE_POSITIVE`/`WONT_FIX` cross-round suppression, and zero-migration dynamic `has_existing_github_thread` detection).
- **M4 (Maintainer Workflow UI, Batch Review API & Full Verification)**: `POST /api/prs/batch-review` (Maintainer/Admin only, 5-PR cap, budget-guarded, per-PR gate isolation), PR Directory multi-facet filtering (Conflict / CI Failing / Draft / Label / Author / Sort) + Batch AI Review selection bar, `Existing Thread` finding badge (auto-unchecked by default), Analytics 1-click Markdown & CSV export, Settings per-repo sandbox network isolation selector, and updated bilingual docs + report.

### 7.2 v1.3 Hard Quality Gate & Live Visual Audit Results
- `python3 scripts/check_i18n.py --strict-ui`: **PASSED** — **796 symmetric keys** across `zh-CN.ts` and `en-US.ts`, **0 raw CJK literals** across all frontend components, `format.ts`, and `api.ts`.
- `uv run ruff check packages apps tests scripts`: **PASSED (0 issues)**.
- `uv run mypy packages apps`: **PASSED (77 source files, 0 issues)**.
- `uv run pytest tests/ -q --ignore=tests/test_postgres_dbos_docker_e2e.py`: **PASSED (82/82 in 63.24s)** — including 9 new v1.3 tests (`test_v1_3_security_hardening.py`: 3, `test_v1_3_secret_scanner.py`: 3, `test_v1_3_test_context_and_dedup.py`: 2, `test_v1_3_batch_review.py`: 1).
- `cd apps/web && npm run typecheck && npm run lint && npm run build`: **PASSED (0 TS errors, 0 ESLint warnings, Next.js 15.5.31 production build succeeded)**.
- **Live Playwright Audit (Headless Chrome against real Postgres 16 upgraded through Alembic `0003` + FastAPI + Next.js on `127.0.0.1:3015`)**:
  - Verified 5 live views (`v1_3_01_prs_filters_batch_dark_en.png`, `v1_3_02_studio_existing_thread_light_en.png`, `v1_3_03_analytics_export_dark_en.png`, `v1_3_04_settings_network_light_en.png`, `v1_3_05_prs_filters_batch_dark_zh.png`):
    - Multi-facet PR triage filters + Maintainer `Batch AI Review (1)` selection bar verified in Dark EN and Dark ZH.
    - `SEATA-TX-010` overlapping seeded GitHub thread automatically shows amber `Existing Thread` badge and defaults to unchecked (`2 finding(s) will publish`).
    - Analytics `Export Markdown` / `Export CSV` buttons and Settings `Network: Bridge (No Metadata)` / `Air-Gapped (none)` selector verified cleanly with **0 console errors**, **0 page errors**, **0 HTTP 5xx**, and **0 CJK leaks**.

---

## 8. DeepReviewer v1.4 Verification Addendum (`954cd2b..dev`)

Following the fourth `/grill-me` production-operations & ecosystem audit, three milestones were completed and verified on `dev` (`main` remains 100% untouched at `391e19a`):

### 8.1 v1.4 Milestone Commits
- **M1 (`4cf73ac`, `ThunGuo <tew@apache.org>`)**: Eliminated 4 production/GHES gaps — forwarded `repo.forge_api_base_url` + `FORGE_CA_BUNDLE` in `routes/reviews.py`, `daily_pr_patrol_cron`, and `staggered_pr_context_and_ci_diagnosis_cron`; localized GitHub publish overflow/supplemental headers strictly to repo `review_language`; added automatic `HTTP 422` inline-comment folding retry (`fallback_folded_inline: true`); registered DBOS `stale-review-run-reaper` (`*/10 * * * *`); added bounded sliding-window auth brute-force lockout (`5 failures / 15m -> HTTP 429 + Retry-After`) on `/api/auth/solo/login` and `/api/setup/solo/init`; upgraded `/api/health` + `/api/health/ready` to execute real PostgreSQL `SELECT 1` probes and wired `docker-compose.quickstart.yml`.
- **M2 (`d4be7fb`, `ThunGuo <tew@apache.org>`)**: Added zero-DB, zero-Docker `deepreviewer review` console entrypoint (`reviewer_core.cli.{main,local_review,sarif}`) supporting `--staged`, `--base <ref>`, auto worktree diff, trusted `base_sha` config loading (`--trust-local-config` override), `$0` deterministic fallback when no LLM key is set, optional `--preflight` & 7-provider live LLM review, `terminal|markdown|json|sarif` (SARIF 2.1.0) outputs, and `--fail-on p0|p1|p2|none` exit codes.
- **M3 (CI Template, Docs & Full Verification)**: Added `docs/github-actions-cli-sarif.yml`, updated `README.md` / `README.zh-CN.md` / `V1_VERIFICATION_REPORT.md`, and verified live `uv run deepreviewer review --base main --no-llm` across all 120 changed files (`0 findings`, valid SARIF 2.1.0).

### 8.2 v1.4 Hard Quality Gate Results
- `python3 scripts/check_i18n.py --strict-ui`: **PASSED** — **796 symmetric keys**, **0 raw CJK literals**.
- `uv run ruff check packages apps tests scripts`: **PASSED (0 issues)**.
- `uv run mypy packages apps`: **PASSED (82 source files, 0 issues)**.
- `uv run pytest tests/ -q --ignore=tests/test_postgres_dbos_docker_e2e.py`: **PASSED (85/85)** — including 3 new v1.4 tests (`test_v1_4_production_hardening.py`: 1, `test_v1_4_local_cli.py`: 2).
- `cd apps/web && npm run typecheck && npm run lint && npm run build`: **PASSED (0 TS errors, 0 ESLint warnings)**.
- `docker compose -f docker-compose.quickstart.yml config --quiet`: **PASSED**.
- Live CLI verification: `uv run deepreviewer --version` (`deepreviewer 1.4.0`) and `uv run deepreviewer review --base main --no-llm --format sarif` validated as clean SARIF 2.1.0 JSON (`0 findings`).
