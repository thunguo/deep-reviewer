# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Apache Seata-Go committers, distributed-systems infrastructure maintainers, and platform engineering teams reviewing high-stakes Pull Requests (especially AI-assisted PRs) across `apache/incubator-seata-go` and arbitrary GitHub repositories. They review complex diffs for 30–90 minutes at a stretch on desktop monitors (dark or bright office light), deciding whether a PR is safe to manually merge, requesting targeted fixes, triaging CI/conflict blockers, and monitoring daily open-PR health.

## Product Purpose

DeepReviewer is a multi-tenant cloud AI Code Review Workbench built on LangChain DeepAgents (`deepagents>=0.7.56`), PostgreSQL + DBOS durable workflows, and isolated per-PR Docker sandboxes. It verifies Pull Requests against latest `master`/`main` merge state—running static audits, Apache Seata-Go distributed transaction invariant checks (AT/TCC/XA/SAGA), real sandboxed E2E/chaos verification, CI log attribution, and conflict patch generation—so maintainers can inspect high-signal evidence and selectively publish verified review comments using their own GitHub identity.

## Positioning

Unlike generic PR comment bots that spam surface-level nitpicks or require org-wide GitHub App installation, DeepReviewer pairs an authentic per-user GitHub OAuth identity with a **4-layer physical Zero-Trust No-Merge boundary** (transport-layer interception blocking all REST/GraphQL merge and protected-branch push calls), **isolated per-PR sandboxes with 48h suspend/reactivate/auto-destroy lifecycle**, **executable `git apply` conflict patches**, and a **pluggable Domain Skill Pack architecture** led by the built-in Apache Seata-Go Distributed Transaction Expert Pack.

## Operating Context

Used daily alongside GitHub Pull Requests, local Go IDEs/terminals, and CI pipelines. Maintainers enter from the Review Queue or Daily Patrol inbox, inspect merge readiness across 6 engineering dimensions, review Split/Unified code diffs with anchored P0/P1/P2 findings, inspect white-box DeepAgents execution traces and RubricMiddleware quality-gate results, verify/copy/publish `git apply` conflict patches, manage 48h workspace lifecycles (Suspend, Re-Review/Wake, Destroy), and configure repos, Skill Packs, and self-hosted `sub2api` multi-protocol model routing.

## Capabilities and Constraints

- **Zero-Trust No-Merge**: Merge operations are physically impossible at the HTTP transport layer (`NoMergeGuardTransport`); the UI must keep this guarantee unmistakable and only allow human-confirmed `COMMENT` or `REQUEST_CHANGES` publishing.
- **Code-First Diff & Selective Publishing**: Split/Unified diffs powered by `@git-diff-view/react` with checkbox selection, suggested fixes, and false-positive feedback that writes rules to `/memories/AGENTS.md`.
- **Workspace 48h Lifecycle**: `PROVISIONING -> ACTIVE -> SUSPENDED -> REACTIVATING -> ACTIVE -> DESTROYED`, showing live TTL countdown, reactivation count, and immediate Suspend / Re-Review / Destroy controls.
- **White-Box Observability**: Live SSE stream of agent stages, loaded Skills, sandbox terminal outputs, and independent RubricMiddleware zero-slop verification.
- **Conflict Patch Studio & CI Diagnostics**: Verified `git apply` unified patch preview, one-click copy, PR comment publishing, and failing/passing GitHub Check Run breakdown.
- **Daily Patrol & Multi-Repo Settings**: DBOS-scheduled open-PR risk table, repo onboarding with auto-matched Skill Packs (`seata-go` / `generic`), and AES-256-GCM encrypted `sub2api` BYOK + Cron settings.
- **Dual Theme Support**: Full dark and light modes, responsive desktop/tablet layout, and automatic `401` session recovery + explicit sign-out.

## Brand Commitments

- Name: **DeepReviewer** (with flagship built-in pack **Seata-Go Pack v2.2**).
- Voice: Calm, authoritative, engineering-first Chinese UI with crisp English technical identifiers (`P0`/`P1`/`P2`, `git apply`, `SUSPENDED`, `SSE Live`, rule IDs, Go symbols).
- Never fabricate metrics, fake approvals, or misleading merge buttons.

## Evidence on Hand

- Live FastAPI backend (`:8000`) + PostgreSQL 16 + Alembic schema + realistic seeded Seata-Go PR #1299 review run (`pkg/datasource/sql/exec/at/update_executor.go`, `pkg/tm/global_transaction.go`, `changes/dev.md`) with real unified diff, 4 structured P0/P1/P2 findings, RubricMiddleware pass record, SSE trace events, verified `git apply` conflict patch, CI check runs, and Daily Patrol report.
- Frontend stack: Next.js 15 App Router, React 19, Tailwind CSS v4, `@git-diff-view/react`, `@tanstack/react-query`, `lucide-react`.

## Product Principles

1. **Evidence leads, chrome recedes**: Code diffs, invariant violations, and verification traces occupy the primary visual stage; metadata and controls stay compact, hairline-separated, and never wrap awkwardly.
2. **Zero-trust clarity without alarm fatigue**: The physical no-merge boundary and verdict severity communicate unmistakably through disciplined semantic color—never neon noise or cluttered banners.
3. **Signal over volume**: Group and filter findings by file and severity (`P0`/`P1`/`P2`), separate blocking invariants from nits, and keep human-in-the-loop publishing deliberate and frictionless.
4. **White-box inspectability**: Agent reasoning, loaded Seata-Go Skills, sandbox commands, and Rubric checks remain inspectable on demand without crowding the code diff.
5. **Precision ergonomics**: Keyboard-first navigation (`⌘K`, `j`/`k`, `s`/`u`, `t`), tabular numerals for scores/TTLs/lines, and consistent component vocabulary across every screen.
