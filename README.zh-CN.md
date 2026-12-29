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
- **零 Webhook 优先 + 可选单仓实时 Webhook**：默认采用错峰 ETag 轮询（`304 Not Modified` 不消耗 GitHub 限流配额），也支持在设置页按仓库单独开启 Webhook + 加密 HMAC 验签，收到 PR 变更立即同步并触发遵循预算护栏的自动预审草稿（绝不自动发评）。
- **自带真实身份 + 纵深零信任安全（防 Fork PR 投毒 + `$0` 密钥泄露扫描 + 沙箱强断网）**：所有 PAT / API Key / Webhook URL 均采用 `AES-256-GCM` 加密落库；`NoMergeGuardTransport` 物理禁 AI 合并；`.deepreviewer/` 与 `AGENTS.md` **严格仅从受信任 `base_sha` 读取**并配合 `<untrusted_pr_data>` 防 Prompt 注入围栏；基于 `detect-secrets` 实现 `$0` 确定性密钥扫描（严格脱敏报 P0）；Docker 沙箱支持单仓 `none` 强断网模式与云元数据屏蔽。
- **仓库级规范自动发现 + 一键 AI 建档**：严格按 `.deepreviewer/ > AI 建档规范 > 内置专家套件 > Generic` 优先级加载，并自动吸收基线 `AGENTS.md` / `CLAUDE.md`；支持预算硬帽 ≤ \$0.30 的一键自动建档、页内编辑器与 `.deepreviewer.zip` 一键导出。
- **三层自适应沙箱 + 通用冲突消解校验**：自定义镜像 / `.devcontainer` → 自动识别 Go / Python / Node / Rust / Java 官方轻量镜像（`1536m` 内存 / `1.5` CPU / `256` PIDs 资源限额）→ 无 Docker 或手动切换时的 `readonly_no_sandbox` 纯只读模式；语义冲突消解与推送全面适配 5 语言、私有仓库及 GHES。
- **7 套主流 LLM 预设 + 预算熔断 + 可导出效能看板**：原生支持 OpenAI、Anthropic、Gemini、DeepSeek、OpenRouter、本地 Ollama 与 Custom 网关，内置零额外依赖 **审查质量与成本效能看板（Analytics）**，追踪 30 天吞吐、API 费用、缓存命中率、意见采纳率与 **规则信噪比排行（FP Rate）**，支持一键导出 **Markdown 周报与 CSV**。
- **私有仓库零泄露克隆 + GHES 全链路贯通**：私有仓拉取通过瞬时 `-c http.extraHeader=AUTHORIZATION: basic <b64>` 注入凭据（绝不落盘 `.git/config`，隔离沙箱零凭据泄露）；全链路支持 GitHub Enterprise Server（含 GraphQL / OAuth 自动推导）与企业内网自签名 CA（`FORGE_CA_BUNDLE`）。
- **维护者全闭环高频台（PR 组合筛选 + 批量审查 + 线程回复/Resolve + 三层降噪去重）**：支持按冲突 / CI 失败 / Draft / Label / 作者组合筛选与排序，支持维护者勾选最多 5 个 PR 一键批量审查；支持行内编辑 AI 意见、新增人工评论与直接回复/AI 拟稿/Resolve GitHub 讨论串；自动去重静态/LLM 重复项与历史 `FALSE_POSITIVE`/`WONT_FIX`，对已有 GitHub 线程重合项默认取消勾选并标「已有讨论」。
- **五语言官方 `tree-sitter` AST + 伴生测试文件 `$0` 自动关联 + 大 PR 防截断**：对 Go / Python / TypeScript-JS / Rust / Java 提取零 Token 外层完整函数/类体、`rg` 跨文件调用者图谱与 **伴生单测覆盖映射**，同步运行五语言编译/静态预检；大 PR 按风险权重优先保留完整 Diff 并生成溢出索引，杜绝尾部漏审。
- **中英 100% 真双语（含后端合入门禁）+ 导读与发评语言解耦**：由 CI 门禁 `python3 scripts/check_i18n.py --strict-ui` 与 `X-UI-Language` 请求头强保证前后端零裸中文残留；内部 5 秒变更导读跟随个人界面语言，而提交至 GitHub 的正式 Review 评论严格遵循仓库 `review_language`（`auto` / `en` / `zh`）。
- **5 套高信号出站通知渠道**：原生支持 Slack、Discord、飞书（含签名校验）、Telegram 与通用 JSON HMAC Webhook，仅推送自动预审草稿就绪、每日巡检摘要与预算预警 3 类高信号事件，支持幂等防重与一键测试。
- **本地 CLI 与无头 CI 审查引擎（`deepreviewer review` + SARIF 2.1.0）**：零 Postgres、零 Docker、零 OAuth，直接在终端或 GitHub Actions/GitLab CI 对 `--staged` 或 `--base origin/main` 复用同一套 `.deepreviewer/`、`AGENTS.md`、`$0` `detect-secrets` 密钥扫描与五语言 AST/伴生测试映射，支持 `terminal` / `markdown` / `json` / `sarif` 输出及 `--fail-on p0|p1|p2|none` 退出码门禁（详见 [`docs/github-actions-cli-sarif.yml`](docs/github-actions-cli-sarif.yml)）。
- **自托管运维加固**：内置 DBOS Worker 定时孤儿任务回收、PostgreSQL Advisory Lock 并发防重、Solo 登录/Setup 防暴力破解（5 次/15 分钟 → HTTP 429）、GitHub Review 发布 `HTTP 422` 自动正文兜底与真实数据库探活 `/api/health/ready`；提供 `python -m deepreviewer_api.cli reset-password` 一键重置 Solo 管理员密码。

---

## 本地 CLI 快速预审（零数据库 / 零 Docker）

```bash
# 提 PR 前检查暂存区（未配 LLM Key 自动降级跑 $0 密钥+规范+AST 扫描，命中 P0 返回退出码 1）
uv run deepreviewer review --staged --no-llm

# 在 CI 中对比主干分支并输出标准 SARIF 2.1.0 上传 GitHub Code Scanning
OPENAI_API_KEY=sk-... uv run deepreviewer review --base origin/main --format sarif --output deepreviewer.sarif
```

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

# 前端中英字典对称与零裸中文门禁 + 生产构建
python3 scripts/check_i18n.py --strict-ui
cd apps/web && npm ci && npm run typecheck && npm run lint && npm run build

# Solo 忘记管理员密码时一键重置
docker compose -f docker-compose.quickstart.yml exec api uv run --no-sync python -m deepreviewer_api.cli reset-password
```

---

## 开源协议

本项目基于 [Apache License 2.0](LICENSE) 开源。
