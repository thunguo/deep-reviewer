# Production Zero-Downtime Upgrade Runbook (`seata.thunguo.space` & Self-Hosted Deployments)

This runbook documents the safe, zero-downtime upgrade procedure from legacy DeepReviewer (`main` @ `391e19a`, pre-Alembic `create_tables()` schema) to **DeepReviewer v1.10.0+**.

---

## 1. Pre-Upgrade Checklist

1. **Take a verified PostgreSQL backup before merging `dev` → `main`:**
   ```bash
   pg_dump "$DATABASE_URL_PLAIN" -Fc -f "/var/backups/deepreviewer-pre-v1_10-$(date +%Y%m%d-%H%M%S).dump"
   ```
2. **Verify backward-compatible environment variables (no breaking renames required):**
   - Legacy `SUB2API_BASE_URL` and `SUB2API_API_KEY` remain supported via Pydantic `AliasChoices` alongside canonical `LLM_BASE_URL` / `LLM_API_KEY`.
   - `GITHUB_OAUTH_CLIENT_ID` / `GITHUB_OAUTH_CLIENT_SECRET` keep Community Mode active automatically on existing databases (`user_count > 0` or `repo_count > 0`).
3. **Optional new v1.10 environment variables (add only if needed):**
   - **Prometheus scraping**: `METRICS_BEARER_TOKEN=<random-32-byte-secret>` (when unset, `/metrics` allows loopback `127.0.0.1` and authenticated Admin sessions only — never publicly exposed).
   - **GitLab OAuth2**: `GITLAB_OAUTH_CLIENT_ID`, `GITLAB_OAUTH_CLIENT_SECRET`, `GITLAB_OAUTH_BASE_URL`, `GITLAB_OAUTH_REDIRECT_URI`.
   - **Enterprise OIDC SSO**: `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI`, `OIDC_DISPLAY_NAME`, `OIDC_ADMIN_GROUPS`, `OIDC_MAINTAINER_GROUPS`, `ADMIN_EMAILS`.
   - **Private CA**: `FORGE_CA_BUNDLE=/path/to/ca-bundle.pem`.

---

## 2. Idempotent Database Migration (`0001` → `0008`)

DeepReviewer v1.10 ships `deepreviewer db-migrate` (backed by `scripts/safe_migrate.py`), which inspects legacy pre-Alembic databases, auto-stamps the exact materialized baseline revision (eliminating `DuplicateTable` errors), and applies additive migrations `0002` through `0008_v1_10_gitlab_refresh` inside PostgreSQL transactional DDL:

- `0002_oss_v1_generalization`: `instance_configs`, `repo_skill_profiles`, `notification_channels`, `notification_deliveries`, per-repo forge/review_language/webhook columns.
- `0003_v1_3_sandbox_network_mode`: per-repo `sandbox_network_mode` (`bridge` | `none`).
- `0004_v1_6_gitlab_resilience`: GitLab PAT columns, fallback LLM failover columns, `retention_days`, `audit_logs`.
- `0005_v1_7_api_tokens`: `api_tokens` (`drv_...` SHA-256 hashed personal tokens).
- `0006_v1_8_checks_yaml`: `repo_skill_profiles.checks_yaml` declarative `$0` policy rules.
- `0007_v1_9_sso_identities`: `users.auth_provider`, `users.external_subject`.
- `0008_v1_10_gitlab_refresh`: `github_credentials.encrypted_gitlab_refresh_token`, `gitlab_token_expires_at`.

Both `.github/workflows/deploy.yml`, `infra/deploy.sh`, and `infra/entrypoint-api.sh` now invoke `deepreviewer db-migrate` / `scripts/safe_migrate.py` automatically. To run manually:

```bash
uv run --no-sync deepreviewer db-migrate
```

---

## 3. Post-Upgrade Verification

1. **API Health & Readiness:**
   ```bash
   curl -fsS http://127.0.0.1:8000/api/health
   curl -fsS http://127.0.0.1:8000/api/health/ready
   ```
   Confirm `"version": "1.10.0"`, `"db_ok": true`, and `"zero_trust_no_merge": true`.
2. **Prometheus Metrics Smoke Check (loopback or Bearer token):**
   ```bash
   curl -fsS http://127.0.0.1:8000/metrics | grep -E "deepreviewer_build_info|deepreviewer_repositories_total"
   ```
3. **Web Frontend & Same-Origin Proxy:**
   - Verify `/` loads without console errors and redirects `/prs`, `/patrol`, `/rules`, `/analytics`, `/settings` cleanly in both Dark/Light and EN/ZH.
   - Verify existing Seata-Go PRs, findings, `AGENTS.md` memory, and GitHub OAuth sign-in continue working without re-authentication issues.

---

## 4. Rollback Plan

All migrations `0002`–`0008` are strictly additive (no destructive column drops or data rewrites). If an application rollback is ever needed:
1. Revert the systemd/Docker deployment to the previous commit (`391e19a`) or previous image tag.
2. Because all added tables and nullable/defaulted columns are ignored by `391e19a`, the legacy binary starts immediately without needing a destructive downgrade; if a clean schema restore is desired, restore the pre-upgrade `pg_dump` snapshot taken in Step 1.
