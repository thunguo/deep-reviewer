# Production Zero-Downtime Upgrade Runbook (`seata.thunguo.space` & Self-Hosted Deployments)

This runbook documents the safe, zero-downtime upgrade procedure from legacy DeepReviewer (`main` @ `391e19a`, pre-Alembic `create_tables()` schema) to **DeepReviewer v1.14.0**.

---

## 1. Pre-Upgrade Checklist

1. **Take a verified PostgreSQL backup before merging `dev` → `main`:**
   ```bash
   pg_dump "$DATABASE_URL_PLAIN" -Fc -f "/var/backups/deepreviewer-pre-v1_14-$(date +%Y%m%d-%H%M%S).dump"
   ```
2. **Verify Cryptographic Secret Hardening (v1.14 Fail-Fast Guard):**
   - When `APP_ENV=production`, DeepReviewer refuses to boot if `APP_SECRET_KEY` or `TOKEN_ENCRYPTION_KEY` is still set to the built-in development default (`dev-secret-key-...` / `AAAA...=`).
   - Confirm your production `.env` already uses strong random values (do **NOT** rotate `TOKEN_ENCRYPTION_KEY` on an existing database without re-encrypting stored credentials!).
3. **Verify Reverse Proxy & Cookie-First Session Headers (v1.12–v1.13):**
   - Confirm `WEB_BASE_URL=https://seata.thunguo.space` (enables `Secure` `HttpOnly` `dr_session` cookies and exact `Origin` CSRF matching).
   - Confirm Nginx / Caddy / Cloudflare forwards `Host` and `X-Forwarded-Host`, does not strip multiple `Set-Cookie` headers, and proxies `/api/*` through the Next.js runtime proxy (`API_INTERNAL_URL=http://127.0.0.1:8000`).
4. **Verify Backward-Compatible & Optional New Env Vars:**
   - Legacy `SUB2API_BASE_URL` and `SUB2API_API_KEY` remain 100% supported via Pydantic `AliasChoices`.
   - **Prometheus scraping**: `METRICS_BEARER_TOKEN=<random-32-byte-secret>` (loopback & Admin sessions allowed by default).
   - **Outbound Webhook SSRF**: `ALLOW_PRIVATE_WEBHOOK_TARGETS=false` (default; keep `false` on internet-facing hosts).
   - **GitLab OAuth2 / Generic OIDC SSO / Private CA**: see `.env.example`.

---

## 2. Idempotent Database Migration (`0001` → `0008`)

DeepReviewer ships `deepreviewer db-migrate` (backed by `scripts/safe_migrate.py`), which inspects legacy pre-Alembic databases, auto-stamps the exact materialized baseline revision (eliminating `DuplicateTable` errors), and applies additive migrations `0002` through `0008_v1_10_gitlab_refresh` inside PostgreSQL transactional DDL (v1.11–v1.14 require **zero** additional schema migrations):

- `0002_oss_v1_generalization`: `instance_configs`, `repo_skill_profiles`, `notification_channels`, `notification_deliveries`, per-repo forge/review_language/webhook columns.
- `0003_v1_3_sandbox_network_mode`: per-repo `sandbox_network_mode` (`bridge` | `none`).
- `0004_v1_6_gitlab_resilience`: GitLab PAT columns, fallback LLM failover columns, `retention_days`, `audit_logs`.
- `0005_v1_7_api_tokens`: `api_tokens` (`drv_...` SHA-256 hashed personal tokens).
- `0006_v1_8_checks_yaml`: `repo_skill_profiles.checks_yaml` declarative `$0` policy rules.
- `0007_v1_9_sso_identities`: `users.auth_provider`, `users.external_subject`.
- `0008_v1_10_gitlab_refresh`: `github_credentials.encrypted_gitlab_refresh_token`, `gitlab_token_expires_at`.

Both `.github/workflows/deploy.yml`, `infra/deploy.sh`, and `infra/entrypoint-api.sh` invoke `deepreviewer db-migrate` automatically. To run manually:

```bash
uv run --no-sync deepreviewer db-migrate
```

---

## 3. Post-Upgrade Verification

1. **API Health, Security Headers & Secret Hardening:**
   ```bash
   curl -fsS http://127.0.0.1:8000/api/health
   curl -fsS http://127.0.0.1:8000/api/health/ready
   curl -fsSI http://127.0.0.1:8000/api/health | grep -iE "x-content-type-options|x-frame-options|referrer-policy"
   ```
   Confirm `"version": "1.14.0"`, `"db_ok": true`, `"zero_trust_no_merge": true`, and `"secrets_hardened": true`.
2. **Prometheus Metrics Smoke Check:**
   ```bash
   curl -fsS http://127.0.0.1:8000/metrics | grep -E "deepreviewer_build_info|deepreviewer_repositories_total"
   ```
3. **Web Frontend, Cookie Auth & Logout Verification:**
   - Open `https://seata.thunguo.space` and confirm zero 401 console errors on `/api/auth/session`.
   - Sign in via GitHub OAuth and confirm redirect lands on `/prs` with NO `?token=` query string.
   - Verify existing Seata-Go PRs, findings, `AGENTS.md` memory, `checks.yaml` Dry-Run Sandbox, AuditLog CSV/JSONL export, and Sign Out persistence across page reloads.

---

## 4. Rollback Plan

All migrations `0002`–`0008` are strictly additive (no destructive column drops or data rewrites). If an application rollback is ever needed:
1. Revert the systemd/Docker deployment to the previous commit (`391e19a`) or previous image tag.
2. Because all added tables and nullable/defaulted columns are ignored by `391e19a`, the legacy binary starts immediately without needing a destructive downgrade; if a clean schema restore is desired, restore the pre-upgrade `pg_dump` snapshot taken in Step 1.
