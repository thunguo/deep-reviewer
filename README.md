<div align="center">

# 🔍 DeepReviewer

**AI 时代的开源社区 Pull Request 深度审查工作台**

专为 **Apache Seata-Go** 打造 · 原生支持通用 GitHub 多仓扩展

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Next.js 15](https://img.shields.io/badge/Next.js-15-000000?logo=next.js&logoColor=white)](https://nextjs.org/)
[![DeepAgents](https://img.shields.io/badge/LangChain-DeepAgents%200.7%2B-1C3C3C?logo=langchain&logoColor=white)](https://docs.langchain.com/oss/python/deepagents/overview)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://www.apache.org/licenses/LICENSE-2.0)

[核心亮点](#-核心亮点) · [使用体验](#-维护者与贡献者如何使用) · [系统架构](#-系统架构) · [快速开始](#-5-分钟快速开始) · [开发与贡献](#-参与贡献)

</div>

---

## ✨ 为什么做 DeepReviewer？

在 AI 辅助编程时代，社区提交 PR 的速度远超人工 Review 的带宽；而泛化的 PR 评论机器人往往只停留在表面语法挑刺，看不懂分布式事务状态机、跑不了真实集成测试、也无法融入 Apache 开源社区的真实协作规范。

**DeepReviewer** 为社区维护者和贡献者提供了一套**以真实合入态验证为核心、严格以人类本人身份确认操作**的云端审查工作台：

- **5 秒看懂一个 PR**：打开 PR 即可看到仅平台内部展示的 **AI 变更导读**（修改意图 + 按模块归类的核心改动 + 点击直达 Diff），无需先啃几百行代码。
- **真正读懂分布式事务**：内置 **Apache Seata-Go 首席专家套件**（8 份领域 `SKILL.md` + 5 套 E2E 侧车拓扑），在隔离沙箱里同步最新主干试合入，结合源码调用链、AST、`go vet`/`go test -race` 深度核查 AT / XA / TCC / Saga 不变量与 Go 1.20 兼容性。
- **后台自动预审，人工一键确认**：新 PR 或新提交到达时在后台自动完成预审生成草稿，**绝不自动发评论、绝不自动合入**；维护者审阅后，一键以**自己登录的 GitHub 账号**把总结与精准行内评论同步到 GitHub。

---

## 🚀 核心亮点

| 能力维度 | 说明 |
|---|---|
| **🧭 AI 变更导读（仅内部参考）** | 自动提炼「为什么改（意图）」与「改了什么（语义改动清单）」，支持点击文件名跳转 Diff；与正式审查报告物理隔离，**绝不随 Review 提交至 GitHub**。 |
| **🛡️ 零信任安全与严格本人身份** | GitHub OAuth 登录 + 个人 Classic PAT（适配 `apache/*` 组织权限限制），凭据 `AES-256-GCM` 落库加密；底层 HTTP 传输层拦截器（`NoMergeGuardTransport`）物理禁止 AI 执行任何合并或保护分支推送，所有人机写操作严格使用操作者本人身份，绝不混用。 |
| **👥 社区三层角色隔离** | 支持 `Admin` / `Maintainer` / `Contributor` 三级权限：贡献者仅见并自检本人提交的 PR；维护者可审查全仓 PR；合并权限严格实时校验登录者本人的 GitHub 仓库写权限。 |
| **⚡ 无人值守自动预审 + 并发防重仲裁** | DBOS 定时探测新开 PR、Draft 转 Ready 或新 Commit 并后台预审为草稿；多人同时点击提交时自动按权限优先级仲裁（高权限胜出），彻底杜绝重复刷屏。 |
| **🔬 隔离沙箱与 48h 弹性生命周期** | 基于裸镜像 + `git worktree` 构建每 PR 专属隔离 Docker Pod 网络（零 `docker.sock`、零 Token 注入），按需拉起 `seata-server` / MySQL / PostgreSQL 侧车；审查完立即挂起释放算力（保留编译缓存 48h），复审秒级唤醒，PR 合并或到期自动销毁。 |
| **🚦 CI 全感知 & 语义冲突消解工作台** | 同步 GitHub Actions Check Runs、自动拉取失败日志生成 AI 根因诊断、支持 Committer 在平台内一键批准首次贡献者工作流；自动识别主干冲突，生成不改变 PR 原意的冲突消解草案与 `git apply` 补丁，经人工预览确认后推送分支或发布评论。 |
| **💰 透明成本观测与 6 维智能降本** | 全链路记录精确 Token 与预估成本并可视化展示；内置三档 PR 风险分级路由、4k 工具输出自动落盘、零成本 `go vet/test` 预检前置、跨 PR Prompt Cache 复用与子代理步数预算，显著降低单 PR 成本且不降检出质量。 |
| **🧩 插件化领域套件（Skill Packs）** | 通用仓库开箱即用（`packs/generic/`），同时支持按仓库自定义领域规则、沙箱镜像、侧车拓扑与 `SKILL.md` 专家知识库（参考旗舰套件 `packs/seata-go/`）。 |

---

## 🧑‍💻 维护者与贡献者如何使用

### 1. 社区维护者（Maintainer / Committer）
1. **扫一眼变更导读**：进入 PR 详情页，左栏直接阅读 AI 提炼的**修改意图 + 核心改动**，点击文件标签跳至对应代码。
2. **聚焦审阅问题**：右栏查看六维合并结论与精准锚定代码行的 P0/P1/P2 发现（Diff 视图默认聚焦有评论的代码区间，可一键展开全量）。
3. **一键提交到 GitHub**：勾选认可的意见，点击「以 `@你的账号` 提交 Review」，总结与行内评论原子同步至 GitHub；标记误报还会自动沉淀至 `/memories/AGENTS.md` 持续进化。
4. **处理 CI 与冲突**：在「CI 与冲突」页一键批准首次贡献者工作流、查看自动 CI 失败诊断，或让 AI 生成主干冲突消解草案，预览 Diff 无误后再推送。

### 2. 社区贡献者（Contributor）
- 使用自己的 GitHub 账号登录后，在「我的 Pull Requests」中查看本人提交的 PR，提前自检规范、CI 失败原因、冲突补丁与事务边界问题，大幅减少来回修改轮次。

---

## 🏗️ 系统架构

```mermaid
flowchart LR
    GH["GitHub (PR / Diff / CI / Timeline)"] <-->|OAuth + PAT / NoMergeGuard| API["FastAPI 控制面 (:8000)"]
    WEB["Next.js 审查工作台 (:3000)"] <-->|REST + 实时 SSE| API
    API <--> PG[("PostgreSQL 16\n业务表 / LangGraph Checkpoint / DBOS")]
    WORKER["DBOS Worker\n自动预审 · 巡检 · 48h 沙箱回收"] <--> PG
    WORKER --> AGENT["LangChain DeepAgents\n风险分级路由 + 专家子代理 + Skill Packs"]
    API --> AGENT
    AGENT <--> GW["LLM 网关 (OpenAI / Anthropic / Gemini)"]
    AGENT <--> POD["隔离 Docker Pod 沙箱\ngit worktree + 按需 Seata/DB 侧车"]
```

### 目录结构

```text
seata-go-reviewer/
├── apps/
│   ├── api/                 # FastAPI REST / OAuth / SSE / 并发仲裁控制面
│   ├── worker/              # DBOS 持久化后台任务（自动预审、PR 合并探测、每日巡检、48h 回收）
│   └── web/                 # Next.js 15 + Tailwind v4 + @git-diff-view/react 工作台
├── packages/
│   ├── pack_sdk/            # 领域套件加载器、确定性规范校验与 AST 解析
│   └── reviewer_core/       # DeepAgents 编排、成本追踪、沙箱驱动、冲突消解、GitHub 网关
├── packs/
│   ├── seata-go/            # Apache Seata-Go 旗舰专家套件（8 Skills / 5 E2E 拓扑 / Rubric / Dockerfile）
│   └── generic/             # 通用 GitHub 仓库基础审查套件
├── infra/                   # Docker Compose 一键部署与前后端镜像构建文件
└── tests/                   # 零信任禁合并、RBAC、并发仲裁、沙箱生命周期等端到端测试
```

---

## ⚡ 5 分钟快速开始

### 前置依赖
- **Python 3.12+** 与 [`uv`](https://docs.astral.sh/uv/)
- **Node.js 20+** 与 `npm`
- **Docker**（用于运行 PostgreSQL 16 及 PR 隔离沙箱）

### 1. 克隆并准备环境变量

```bash
git clone https://github.com/thunguo/seata-go-reviewer.git
cd seata-go-reviewer
cp .env.example .env
```

打开 `.env` 按需填写：
- **本地快速体验**：保持 `ENABLE_DEV_AUTH=true`，无需配置 GitHub OAuth 即可一键切换体验 `Admin` / `Maintainer` / `Contributor` 三种角色。
- **接入真实 GitHub 仓库**：配置 `GITHUB_OAUTH_CLIENT_ID`、`GITHUB_OAUTH_CLIENT_SECRET`、`ADMIN_GITHUB_LOGINS`，以及你的 LLM 网关 `SUB2API_BASE_URL` / `SUB2API_API_KEY`。
- **Apache 组织仓库提示**：由于 `apache/*` 组织限制第三方 OAuth App 写权限，登录后可在左下角个人菜单加密绑定本人 **GitHub Classic PAT**（勾选 `public_repo` + `workflow`）以启用一键提交 Review、审批 CI 与推送冲突消解分支。

### 2. 启动基础服务与构建沙箱镜像

```bash
# 启动 PostgreSQL 16（如需 Langfuse 可观测性，追加 --profile observability）
docker compose -f infra/docker-compose.yml up -d postgres

# 可选：构建 Seata-Go 双版本 Go 1.20/1.25 隔离沙箱镜像
docker build -t deepreviewer/sandbox-seata-go:go1.20-go1.25 -f packs/seata-go/Dockerfile.sandbox packs/seata-go
```

### 3. 启动后端 API、DBOS Worker 与前端工作台

```bash
# 安装 Python 依赖并初始化数据库迁移
uv sync --python 3.12
uv run alembic upgrade head

# 终端 1：启动 FastAPI 控制面 (http://localhost:8000)
uv run uvicorn deepreviewer_api.main:app --host 0.0.0.0 --port 8000

# 终端 2：启动 DBOS 后台 Worker（定时自动预审 / 巡检 / 48h 沙箱清理）
uv run python -m deepreviewer_worker.main

# 终端 3：启动 Next.js 工作台 (http://localhost:3000)
cd apps/web && npm install && npm run dev
```

打开浏览器访问 **[http://localhost:3000](http://localhost:3000)** 即可开始使用。

> 生产服务器（Ubuntu 22.04/24.04）可使用内置一键部署脚本自动完成环境初始化、PostgreSQL 16、沙箱镜像构建、`systemd` 守护进程与 Caddy 自动 HTTPS：
> ```bash
> ./infra/bootstrap-ubuntu.sh
> # 填写生产 .env（chmod 600 .env）后执行：
> ./infra/deploy.sh --setup-caddy
> ```

---

## 🧩 为你的仓库定制 Skill Pack

想要让 DeepReviewer 像懂 Seata-Go 一样懂你的核心仓库？只需在 `packs/` 下新建一个目录：

```text
packs/my-project/
├── pack.yaml            # 仓库匹配规则、默认主干、沙箱镜像与工具链声明
├── rubric.md            # 独立质量门禁打分标准（RubricMiddleware）
├── skills/              # 按模块拆分的渐进式 SKILL.md 专家手册
│   └── core-invariants/
│       └── SKILL.md
└── sidecars/            # 可选：E2E 集成测试所需的侧车服务拓扑 YAML
```

启动服务后 `PackRegistry` 会自动扫描并匹配对应仓库，无需改动核心引擎代码。

---

## 🤝 参与贡献

欢迎通过 Issue 或 Pull Request 一起完善 DeepReviewer（包括新的领域 Skill Pack、沙箱驱动适配、前端交互打磨与成本优化策略）！

提交 PR 前请确认本地检查全部通过：

```bash
# 后端代码规范、静态类型与测试
uv run ruff check packages apps tests
uv run mypy packages apps
uv run pytest

# 前端类型检查、Lint 与生产构建
cd apps/web && npm run typecheck && npm run lint && npm run build
```

更多产品理念与设计约束请参阅 [PRODUCT.md](./PRODUCT.md)。
