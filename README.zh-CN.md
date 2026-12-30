<div align="center">

# DeepReviewer

**零 Webhook · 自带身份的开源自托管 AI PR / MR 审查工作台与研发左移工具链**

[English](README.md) · [简体中文](README.zh-CN.md)

[![CI](https://img.shields.io/github/actions/workflow/status/thunguo/deep-reviewer/ci.yml?label=CI)](.github/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Multi-Arch GHCR](https://img.shields.io/badge/docker-amd64%20%7C%20arm64-2496ED.svg)](docker-compose.quickstart.yml)
[![MCP Ready](https://img.shields.io/badge/MCP-Cursor%20%7C%20Claude%20Code%20%7C%20Antigravity-6366F1.svg)](#路径-2--研发左移本地-cligit-hooks-与-ide-mcp-桥接)

</div>

---

**DeepReviewer** 是一款面向开源项目维护者与研发团队的自托管 AI 代码审查工作台与研发左移审计引擎，专为**不愿或无法安装第三方 GitHub App / Webhook / 刷屏机器人**的仓库而设计。

支持按需渐进接入：你可以先用 **5 行零服务器 `$0` GitHub Action / GitLab CI** 跑起团队规范审计；再在本地安装 **Git Pre-Commit Hook 与 `deepreviewer mcp`** 直连 Cursor / Claude Code / Antigravity；也可以 **60 秒自托管完整 Web 工作台**，一站覆盖 **GitHub.com、GitHub Enterprise Server (GHES)、GitLab.com 与自托管 GitLab CE/EE**。

> **生产实战验证**：DeepReviewer 持续为 Apache Seata-Go 社区提供在线 PR 审查服务（[seata.thunguo.space](https://seata.thunguo.space)），仓库内置的 [`packs/seata-go/`](packs/seata-go/) 即为高复杂度分布式事务领域的旗舰专家套件示例。

---

## DeepReviewer v1.9 核心特性

- **双代码托管平台全链路闭环（GitHub / GHES + GitLab CE/EE）**：零 Webhook ETag 错峰轮询为默认一等公民（`304 Not Modified` 不消耗限流配额），也支持按仓库单独开启 GitHub / GitLab Webhook；私有仓库通过瞬时认证头拉取（GitHub `x-access-token:` / GitLab `oauth2:` + `refs/merge-requests/<iid>/head`，绝不落盘 `.git/config`），支持自签名根证书 `FORGE_CA_BUNDLE`。
- **声明式 `$0` 自定义策略规则引擎（`.deepreviewer/checks.yaml`）**：纯 Python 零 Shell 执行面，支持 5 大原语（`added_line_regex`、`protected_paths`、`required_companion`、`forbidden_files`、`pr_size_limit`），严格从可信 `base_sha` 加载防 Fork PR 投毒；一份规则在**云端审查、本地 CLI、Git Hooks、IDE MCP、CI Action 五端 100% 一致**，并支持在 Web「仓库规则与记忆」编辑器在线校验与 `.deepreviewer.zip` 导出。
- **研发左移：双模 `deepreviewer mcp` + 无损 Git Hooks**：基于官方 `mcp` Python SDK 打造 stdio MCP Server，零配置即可向 Cursor / Claude Code / Antigravity / Windsurf 暴露 `.deepreviewer/` + `AGENTS.md` + `checks.yaml` 规范与本地 `$0` 预审；配置 `drv_...` 个人 API Token 后还可直接拉取远端 PR 审查发现并在编辑器内修复与标记状态；`deepreviewer install-hooks` 采用 marker block 无损挂载 `pre-commit`/`pre-push`，绝不破坏已有 husky 钩子。
- **极速人机共治审查台（真路径路由 + 全键盘流 + 真实个人身份发评）**：支持直链分享（`/prs/<id>`、`/rules`、`/patrol`、`/settings/*`）、全局仓库切换与纯键盘审查流（`j`/`k`、`a`/`w`、`c`、`?`）；支持增量提交复审、行内编辑 AI 草案、人工新增评论、直接回复/AI 拟稿/Resolve 讨论串，并**严格以你本人的 GitHub/GitLab 账号**提交评审与合并。
- **企业级多人身份认证（GitHub OAuth + GitLab OAuth2 + 通用 OIDC SSO）**：支持 Keycloak / Okta / Authentik / Authelia / 自托管 GitLab 一键多人登录，基于 `PyJWT` 完成 RS256/ES256 JWKS 公钥校验与无状态签名 Cookie (`state`/`nonce`/PKCE `S256`)，支持 GitLab 仓库权限自动同步、OIDC Groups/Email 角色映射、防跨提供商账号劫持隔离及 `auth.sso_login` 审计留痕。
- **纵深零信任安全与治理审计**：`NoMergeGuardTransport` 物理阻断 GitHub / GHES / GitLab 全部 AI 合并与受保护分支提交；`drv_...` 个人 API Token 仅存 SHA-256 哈希并在 HTTP 层对所有对外发评/Approve/Merge 硬返回 `403`；基于 `detect-secrets` 实现 `$0` 密钥泄露扫描与脱敏；内置追加式 **安全与治理审计日志（AuditLog）**。
- **7 套主流 LLM 预设 + 自动容灾 Failover + 预算与效能看板**：原生支持 OpenAI、Anthropic、Gemini、DeepSeek、OpenRouter、本地 Ollama 与 Custom 网关；内置 `ResilientChatModel` 自动备用厂商容灾（429/超时/5xx 无缝切换）、日/月预算熔断与可导出 Markdown/CSV 的效能与误报率看板。
- **自托管运维加固**：幂等安全迁移脚本 `scripts/safe_migrate.py`（`deepreviewer db-migrate`）自动识别并安全升级历史 `create_tables()` 存量库；DBOS 每日数据留存自动裁剪（清理过期 Trace/旧 Diff，永久保留 Finding 与 `AGENTS.md` 记忆）；三层自适应沙箱支持单仓 `none` 强断网与免 Docker `readonly_no_sandbox`。

---

## 三种渐进式上手路径

### 路径 1 — 零服务器 CI（GitHub Action & GitLab CI）

无需数据库与后端服务，5 行 YAML 即可在 PR / MR 中跑通 `.deepreviewer/checks.yaml` + 密钥扫描 + 五语言 AST 审计。

#### GitHub Actions（[`action.yml`](action.yml)）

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
          mode: deterministic       # 默认 $0 静态审计（也可切 'llm' 并传 api-key + provider）
          fail-on: p0               # p0 | p1 | p2 | none
          sarif-file: deepreviewer.sarif

      - if: always() && steps.review.outputs.sarif-file != ''
        uses: github/codeql-action/upload-sarif@v3
        with:
          sarif_file: ${{ steps.review.outputs.sarif-file }}
```

#### GitLab CI 原生 Code Quality 报告（[`templates/gitlab-ci-deepreviewer.yml`](templates/gitlab-ci-deepreviewer.yml)）

```yaml
include:
  - remote: "https://raw.githubusercontent.com/thunguo/deep-reviewer/dev/templates/gitlab-ci-deepreviewer.yml"
```

自动生成标准 GitLab Code Quality JSON（`--format gitlab-codequality`），在 GitLab MR Diff 界面原生高亮展示审查问题。

---

### 路径 2 — 研发左移：本地 CLI、Git Hooks 与 IDE MCP 桥接

```bash
# 1. 自动识别仓库语言并无损初始化 `.deepreviewer/`（`pack.yaml`、`checks.yaml`、`rubric.md`）
uv run deepreviewer init

# 2. 一键体检本地工具链、`.deepreviewer/` 配置合法性、Hooks 及远端实例连通性
uv run deepreviewer doctor

# 3. 无损安装本地 $0 pre-commit 钩子（保留已有 husky / 自定义钩子）
uv run deepreviewer install-hooks --hook pre-commit --fail-on p0

# 4. 本地终端审计暂存区或对比主干分支
uv run deepreviewer review --staged --no-llm
uv run deepreviewer review --base origin/main --format sarif --output deepreviewer.sarif
uv run deepreviewer review --base origin/main --format gitlab-codequality --output gl-code-quality-report.json

# 5. 随时无损卸载 DeepReviewer 钩子块
uv run deepreviewer uninstall-hooks
```

#### 接入 Cursor / Claude Code / Antigravity / Windsurf（`deepreviewer mcp`）

零配置即可本地使用 `get_repo_rules` 与 `review_local_changes`；在 Web 端 **系统设置 → 沙箱与安全** 生成 `drv_...` 个人 API Token 并填入后，还可解锁远端 `list_remote_prs`、`get_pr_findings`、`trigger_remote_review`、`submit_finding_feedback` 全闭环：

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

### 路径 3 — 60 秒自托管完整工作台（零 `.env` / 零 OAuth / 零 Webhook）

```bash
# 1. 下载单文件 Quickstart 编排配置
curl -fsSLO https://raw.githubusercontent.com/thunguo/deep-reviewer/dev/docker-compose.quickstart.yml

# 2. 启动 Postgres 16 + API + Worker + Web（多架构镜像，同源 /api/* 代理跨域名通用）
docker compose -f docker-compose.quickstart.yml up -d

# 3. 查看首次启动打印的一次性 Setup Token
docker compose -f docker-compose.quickstart.yml logs api | grep -A3 "One-Time Setup Token"
```

浏览器打开 **`http://localhost:3000`**，按 4 步引导完成初始化：
1. 填入日志中的 **Setup Token** 并设置管理员密码；
2. 绑定本人的 **GitHub PAT** 或 **GitLab PAT**（支持云端与自托管实例）；
3. 选择 **7 套 LLM 预设**（可选配备用 Failover 容灾通道）并测试连通性；
4. 添加首个仓库即可零 Webhook 自动同步并进入审查工作台。

---

## 本地开发与质量门禁

```bash
# 启动本地 PostgreSQL 16
docker compose -f infra/docker-compose.yml up -d postgres

# 后端依赖、幂等安全迁移与全量检查
uv sync
uv run deepreviewer db-migrate
uv run ruff check packages apps tests
uv run mypy packages apps
uv run pytest tests/ -q --ignore=tests/test_postgres_dbos_docker_e2e.py

# 前端中英字典 100% 对称与零裸中文门禁 + 生产构建
python3 scripts/check_i18n.py --strict-ui
cd apps/web && npm ci && npm run typecheck && npm run lint && npm run build

# Solo 忘记管理员密码时一键重置
docker compose -f docker-compose.quickstart.yml exec api uv run --no-sync python -m deepreviewer_api.cli reset-password
```

---

## 开源协议

本项目基于 [Apache License 2.0](LICENSE) 开源。
