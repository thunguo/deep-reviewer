<div align="center">

# DeepReviewer

**零 Webhook · 自带身份的开源自托管 AI PR 审查工作台**

[English](README.md) · [简体中文](README.zh-CN.md)

[![CI](https://img.shields.io/github/actions/workflow/status/thunguo/deep-reviewer/ci.yml?label=CI)](.github/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Multi-Arch GHCR](https://img.shields.io/badge/docker-amd64%20%7C%20arm64-2496ED.svg)](docker-compose.quickstart.yml)

</div>

---

**DeepReviewer** 是一款面向开源项目维护者与研发团队的自托管 AI 代码审查工作台，专为**不愿或无法安装第三方 GitHub App / Webhook / 刷屏机器人**的仓库而设计。

它部署在你自己的机器或服务器上，通过 **ETag 零配额消耗轮询**静默发现新 PR，在隔离沙箱（或免容器静态只读模式）中完成深度代码审查，将草案沉淀在清爽的分栏工作台中由你逐条把关，最终**以你本人的真实 GitHub 身份**一键提交高质量 Review。

> **生产实战验证**：DeepReviewer 持续为 Apache Seata-Go 社区提供在线 PR 审查服务（[seata.thunguo.space](https://seata.thunguo.space)），仓库内置的 [`packs/seata-go/`](packs/seata-go/) 即为高复杂度分布式事务领域的旗舰专家套件示例。

---

## 核心特性

- **60 秒单人极简启动（Solo Quickstart）**：无需配置 `.env`、无需申请 GitHub OAuth App、无需公网域名与 Webhook；启动后在浏览器引导页填入一次性 Setup Token、个人 PAT 与任意 LLM API Key 即可开用。
- **渐进式升级社区/团队模式（Community Mode）**：配置 GitHub OAuth 即可切换多人模式，自动按仓库同步真实 GitHub 权限（`admin/maintain/write` → Maintainer，`read` → Contributor 并支持每日自审配额限流）。
- **零 Webhook 优先 + 可选单仓 Webhook**：默认采用错峰 ETag 轮询（`304 Not Modified` 不消耗 GitHub 限流配额），也支持在设置页按仓库单独开启 Webhook 与加密 HMAC 验签。
- **自带真实身份 + 物理禁 AI 合并**：所有 PAT / API Key / Webhook URL 均采用 `AES-256-GCM` 加密落库；`NoMergeGuardTransport` 在 HTTP 传输层物理拦截所有 GitHub.com 与 GHES 合并接口，AI 永远无法自动合并 PR。
- **仓库级规范自动发现 + 一键 AI 建档**：严格按 `.deepreviewer/ > AI 建档规范 > 内置专家套件 > Generic` 优先级加载，并自动吸收仓库内 `AGENTS.md` / `CLAUDE.md`；支持预算硬帽 ≤ \$0.30 的一键自动建档、页内编辑器与 `.deepreviewer.zip` 一键导出。
- **三层自适应沙箱**：自定义镜像 / `.devcontainer` → 自动识别 Go / Python / Node / Rust / Java 官方轻量镜像（`1536m` 内存 / `1.5` CPU / `256` PIDs 资源限额）→ 无 Docker 或手动切换时的 `readonly_no_sandbox` 纯只读静态分析模式。
- **7 套主流 LLM 预设 + 3 档路由 + 日/月预算熔断**：原生支持 OpenAI、Anthropic、Gemini、DeepSeek、OpenRouter、本地 Ollama 与 Custom 网关，严格按厂商能力隔离协议参数，支持日/月美元预算 80% 预警与 100% 自动预审熔断。
- **中英双语界面 + 阅读导读与仓库发评语言解耦**：工作台支持一键切换中文 / English，内部 5 秒变更导读跟随个人界面语言，而提交至 GitHub 的正式 Review 评论按每个仓库的 `review_language`（`auto` / `en` / `zh`）生成，并在提交按钮旁给出显式语言提示。
- **5 套高信号出站通知渠道**：原生支持 Slack、Discord、飞书（含签名校验）、Telegram 与通用 JSON HMAC Webhook，仅推送自动预审草稿就绪、每日巡检摘要与预算预警 3 类高信号事件，支持幂等防重与一键测试。

---

## 60 秒 Docker 快速启动

```bash
# 1. 下载单文件 Quickstart 编排配置
curl -fsSLO https://raw.githubusercontent.com/thunguo/deep-reviewer/main/docker-compose.quickstart.yml

# 2. 启动 Postgres 16 + API + Worker + Web（预构建双架构镜像，支持任意域名零重编）
docker compose -f docker-compose.quickstart.yml up -d

# 3. 查看首次启动打印的一次性 Setup Token
docker compose -f docker-compose.quickstart.yml logs api | grep -A3 "One-Time Setup Token"
```

浏览器打开 **`http://localhost:3000`**，在引导页依次填入：
1. 启动日志中的 **Setup Token** 与管理员登录密码；
2. 本人的 **GitHub Personal Access Token**（支持 GitHub.com 与 GitHub Enterprise Server）；
3. 选择 **LLM 厂商预设**（OpenAI / Anthropic / Gemini / DeepSeek / OpenRouter / Ollama / Custom）与性价比档位（省钱 / 均衡 / 深度），点击测试验证连通性；
4. 填入首个监听仓库（如 `owner/repo`），点击完成即可进入审查工作台。

---

## 本地开发与质量门禁

```bash
# 启动本地 PostgreSQL 16
docker compose -f infra/docker-compose.yml up -d postgres

# 后端依赖、数据库迁移与全量检查
uv sync
uv run alembic upgrade head
uv run ruff check packages apps tests scripts
uv run mypy packages apps
uv run pytest tests/ -q --ignore=tests/test_postgres_dbos_docker_e2e.py

# 前端中英字典对称门禁与生产构建
python3 scripts/check_i18n.py
cd apps/web && npm ci && npm run typecheck && npm run lint && npm run build
```

---

## 开源协议

本项目基于 [Apache License 2.0](LICENSE) 开源。
