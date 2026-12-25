# Seata-Go DeepReviewer：基于 DeepAgents 的分布式事务专家级云端 Code Review 服务设计规划

> [!IMPORTANT]
> 本文档基于对已克隆仓库 [incubator-seata-go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go)（`v2.2.0`，Go 1.20 基线）、[incubator-seata-go-samples](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go-samples)（Go 1.25 E2E 套件）以及 **LangChain `deepagents` (`v0.7.56`)** 源码的逐层下探调研编写，旨在在编码前对齐架构边界、开源复用选型与核心工程决策。

---

## 一、 为什么传统 AI Review 工具无法胜任 Seata-Go？（AI 时代的分布式事务代码审查哲学）

市面上主流的开源/商业 PR 审查工具（如 `qodo-ai/pr-agent` 等基于 Diff-to-Prompt 的静态审查器）在面对 Apache Seata-Go 这类底层分布式事务基础设施时存在根本性盲区：

1. **AI 生成代码的“表面合法性陷阱”（AI Slop & 幻觉）**
   - **Go 版本语义错位**：[go.mod](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/go.mod#L1-L3) 明确锁定 `go 1.20`（CI 在 [build.yml](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/.github/workflows/build.yml) 与 [unit-test.yml](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/.github/workflows/unit-test.yml) 强制使用 `Go 1.20.14` 编译测试），而现代大模型默认生成 Go 1.21+ 标准库（`slices`、`maps`、`log/slog`、`min/max`、`context.WithoutCancel`）或假设 Go 1.22+ 的 `for _, v := range` 循环变量独立捕获语义——这在 Go 1.20 下要么直接编译失败，要么在并发协程中引入致命的数据竞争。
   - **局部自洽但破坏全局事务状态机**：AI 极擅长写出“单函数逻辑通顺、带 Mock 单测且能过编译”的补丁，但往往破坏两阶段提交（2PC）跨进程/跨阶段契约（例如用 `fmt.Errorf("...: %w", err)` 包装了 `*serr.SeataError`，却不知道外层使用了裸类型断言 `err.(*serr.SeataError)`，直接导致脏写不可重试错误退化为无限重试或错误返回一阶段状态码）。
   - **伪造/脆弱的测试**：AI 习惯使用 `gomonkey/v2` 打运行时函数补丁（在内联与高版本 Go/ARM64 下极易崩溃，仓库正着力去 `gomonkey` 化），或仅用 `sqlmock` 验证自己刚写的错误 SQL，而不验证真实 Seata TC（Java Netty Server）与 MySQL/PostgreSQL 的二阶段交互。

2. **我们的核心审查哲学：Evidence-Driven & Execution-Verified（证据驱动 + 执行验证）**
   - **不止读 Diff，更读调用链与状态机不变量**：任何涉及 TM/RM/TC 协议、SQL 解析/前后镜像、连接池生命周期、Fence 状态机、锁冲突退避的改动，必须沿调用图做全链路不变量推演。
   - **像 `seata-go-samples` 一样写集成测试与极端边界测试**：Agent 拥有真实沙箱执行权，能一键拉起隔离的 `Seata Server (TC) + MySQL/PostgreSQL` 容器拓扑，通过 `go mod edit -replace` 将当前 PR 代码接入 `samples` 模板，动态编写并运行**正常提交 / 全局回滚 / 脏写拦截 / 空回滚与防悬挂 / TC 断连重注册 / `-race -count=20` 并发压测**。
   - **零噪音（Zero Slop Comments）**：利用 `deepagents` 原生的 `RubricMiddleware` 自评估门禁——每一条指出的缺陷都必须附带**精确代码位置 + 触发故障的时序/输入条件 + 实测日志或 AST 证据**，拒绝泛泛而谈的“建议增加日志/注意并发安全”。

---

## 二、 深度下探 Seata-Go 与 Samples 后的领域知识底座

通过对两个仓库源码和近 50 次提交历史的扫描，Review Agent 必须内化以下 **Seata-Go 专属硬核知识图谱**（将沉淀为 DeepAgents 的渐进式 `Skills` 与 `Memory`）：

### 2.1 Seata-Go 核心模块与 15 大高危审查不变量

| 领域模块 | 核心源码路径 | Review Agent 必查的分布式事务不变量与真实高危陷阱 |
| :--- | :--- | :--- |
| **TM 全局事务与传播** | [transaction_executor.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/tm/transaction_executor.go)<br>[context.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/tm/context.go) | 1. **嵌套事务上下文隔离**：`transferTx(ctx)` 必须派生独立 `*ContextVariable`，防止内层 `Participant` / `RequiresNew` / `NotSupported` 篡改外层 `Launcher` 角色导致外层漏提交（参考 `#1161`）。<br>2. **一阶段 Context 取消导致二阶段丢失**：一阶段因超时/取消退出时，`defer CommitOrRollback` 若直接复用已 `Done` 的 `ctx` 进入 `backoff.New(ctx)`，会导致 `GlobalRollbackRequest` 一次都不发（参考 `#1160`）。<br>3. **`backoff` 零值陷阱**：[backoff.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/util/backoff/backoff.go) 中 `MaxRetries == 0` 代表**无限重试**而非不重试。 |
| **AT 模式（SQL AST / 镜像 / UndoLog / 全局锁）** | [conn_at.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/datasource/sql/conn_at.go)<br>[tx_at.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/datasource/sql/tx_at.go)<br>[undo.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/datasource/sql/undo/base/undo.go) | 4. **多数据源方言与元数据隔离**：严禁包级全局缓存污染多 `resourceId`（MySQL / PostgreSQL / MariaDB / Oracle 混用，参考 `#1207`, `#1227`）。<br>5. **SQL AST 参数提取盲区**：`traversalArgs` 对括号表达式 `ParenthesesExpr`、复合主键 `RowExpr`、子查询、`UPDATE JOIN`、`INSERT ON DUPLICATE KEY UPDATE`（批次混合插入+更新回滚漏删、缺少 `driver.ErrSkip` 降级）的边界处理。<br>6. **一阶段原子提交顺序**：必须严格遵循 `BranchRegister(拿全局锁) -> 同连接 FlushUndoLog -> commitOnLocal -> BranchReport`；二阶段空 UndoLog 必须写入 `LogStatus=1 (GlobalFinished)` 防悬挂屏障（依赖 `UNIQUE KEY (xid, branch_id)`）。<br>7. **脏写校验与错误包装陷阱**：[at_resource_manager.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/datasource/sql/at_resource_manager.go) 必须使用 `errors.As` 识别 `*serr.SeataError`，严格区分 `PhasetwoRollbackFailedUnretryable`（脏写停重试）与 `Retryable`（网络抖动需重试）。<br>8. **全局锁冲突退避**：`selectForUpdateExecutor` 遇到 `lockConflictError` 必须 `ROLLBACK TO SAVEPOINT` 释放本地行锁后再退避重试，防止与全局锁死锁。 |
| **database/sql 连接池生命周期** | [rows_commit_on_close.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/datasource/sql/rows_commit_on_close.go)<br>[conn_xa.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/datasource/sql/conn_xa.go) | 9. **`RowsCommitOnClose` 连接池卡死**：AT/XA `autoCommit` 下执行 `SELECT ... FOR UPDATE` 会将事务提交推迟到 `rows.Close()`；任何提前退出漏调 `rows.Close()` 都会永久卡死连接与行锁。<br>10. **无 Context 调用逃逸全局事务**：调用 `db.Exec/Query/Begin`（不带 `Context`）会导致 `tm.IsGlobalTx(ctx)==false`，静默脱离分布式事务且无 `undo_log`。 |
| **XA 模式多数据库适配** | [xa_resource_manager.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/datasource/sql/xa_resource_manager.go) | 11. **物理连接保持（`ShouldBeHeld`）**：MySQL < `8.0.29`、MariaDB、Oracle 要求 `XA PREPARE` 与 `XA COMMIT/ROLLBACK` 在同一物理连接执行，`ResetSession` 必须安全 `detachHeldConnection` 且超时清理器不能遗漏孤儿连接；Oracle `gtrid`/`bqual` 严禁超 64 字节且不支持 `XA_END(TMFAIL)`。 |
| **TCC 与 Fence 防悬挂表** | [tcc_service.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/rm/tcc/tcc_service.go)<br>[tcc_fence_wrapper_handler.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/rm/tcc/fence/handler/tcc_fence_wrapper_handler.go) | 12. **Fence 与业务 SQL 同本地事务**：`tcc_fence_log` 的状态流转（`1=Tried, 2=Committed, 3=Rollbacked, 4=Suspended`）必须与业务 SQL 共享**同一个 `*sql.Tx`**（严禁双连接双事务及 `defer` 中 `err :=` 变量遮蔽泄漏锁）；二阶段返回 `(false, nil)` 必须判定为可重试失败（`#1202`）；空回滚与幂等重复请求必须跳过业务回调。 |
| **Getty / gRPC 通信与 Java TC 二进制协议** | [readwriter.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/remoting/getty/readwriter.go)<br>[constant.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/protocol/message/constant.go) | 13. **Seata Protocol v1 字节级兼容**：16 字节帧头（`0xdada`）、`MessageType` 与 `TransactionErrorCode` 的 `iota` 偏移、`WriteString16Length` 溢出截断与 `ReadString32Length` 畸形包 OOM 防护（`#1167`, `#1214`, `#1215`）。<br>14. **TC 重连与多节点路由**：断线重连后必须通过 `SessionOpenHook` 在新连接上重放 `RegisterRMRequest`（`#1195`, `#1216`）；IPv6 XID 协调者地址解析不能用裸 `strings.Split(xid, ":")`（`#1228`）；二阶段响应必须原路发回发起请求的 TC Session。 |
| **跨进程传播与 Saga** | [gin_transaction_middleware.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/integration/gin/gin_transaction_middleware.go)<br>[grpc_transaction_interceptor.go](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/pkg/integration/grpc/grpc_transaction_interceptor.go) | 15. **元数据传递与并发安全**：gRPC 客户端注入 `TX_XID` 严禁用 `metadata.NewOutgoingContext` 覆盖已有 Header（应追加）；Gin 需注意 `ContextWithFallback = true`；单例禁止无原子保护的 `if instance == nil { once.Do(...) }` 双检锁数据竞争；Saga 重试 `BackoffRate`（`#1254`）、反射 `nil` 参数（`#1235`）与时间单位转换（ms vs ns）必须严查。 |

### 2.2 仓库 CI 全景门禁与 ASF 贡献规范（100% 精确对齐）

Review Agent 对仓库的 **13 个 GitHub Actions 工作流**和贡献规范具备完整感知：

- **禁止修改 `changes/` 目录 + 强制双语 `release-note` 代码块**：[changelog-policy.yml](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/.github/workflows/changelog-policy.yml) 是 `.asf.yaml` 强制门禁——**任何修改 `changes/` 下文件的 PR 都会直接被 CI 拦截**；PR 正文必须包含合法的 ```` ```release-note ```` 块（`NONE`，或包含 `type: feature|bugfix|optimize|test|docs` + `en:` + `zh:`）。
- **PR 标题与合并策略**：禁止 `[WIP]` / `WIP` 前缀（[labeler.yml](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/.github/workflows/labeler.yml) `block-wip` 任务）；采用 `feature:` / `bugfix:` / `optimize:` / `test:` / `docs:` 或 `fix(module):` 规范前缀；目标分支为 `master`（Squash-only 合并）。
- **双版本 Go 矩阵与交叉编译**：
  - 核心编译与 Lint：Go `1.20.14`（含 `GOOS=linux GOARCH=riscv64 go build ./...` 交叉编译检查！）。
  - 单元测试：`go test -v ./... -race -coverprofile=coverage.out -covermode=atomic`（配合 MySQL 8.0 服务 `SEATA_GO_TEST_MYSQL_DSN`），以及 `./pkg/tm/transaction/...` 在 `1.20.x / oldstable / stable` 下的 `-race -count=20` 防抖压测。
  - 跨仓集成测试：Go `1.25.x` 运行 [integrate_test.sh](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/integrate_test.sh)，将 `incubator-seata-go-samples` 中的旧包路径替换为 `seata.apache.org/seata-go/v2` 并 `go mod edit -replace` 指向当前 PR 工作区，依次跑通 7 套 AT/TCC 集成测试与 Saga E2E 测试。
- **代码格式与 ASF 许可证合规**：
  - [goimports.sh](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/goimports.sh)：强制三段式 import 分组（标准库 / 三方库 / `seata.apache.org/seata-go/v2`）。
  - [.golangci.yml](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/.golangci.yml)（CI 使用 `v1.51.0`）：开启 `bodyclose`、`rowserrcheck`、`sqlclosecheck`、`durationcheck`、`govet(shadow)`、`staticcheck`、`ineffassign`、`misspell`、`asciicheck`、`gofmt`。
  - [license.yml](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/.github/workflows/license.yml)（`skywalking-eyes`）：所有新文件必须带 `/* ... */` 风格的 ASF Apache-2.0 头；3 个 Go 标准库衍生文件由 [.licenserc-go-bsd.yaml](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go/.licenserc-go-bsd.yaml) 单独校验 BSD 头；新增 `go.mod` 依赖必须通过 `license-eye dependency check`；GitHub Actions 工作流改动必须符合 ASF Approved Actions 白名单（`#1246`）。

---

## 三、 基于 DeepAgents (`v0.7.56`) 的核心智能体架构设计

我们对 `deepagents` 最新源码（`v0.7.56`）进行了拆解，充分利用其**虚拟文件系统路由（`CompositeBackend`）**、**沙箱协议（`BaseSandbox`）**、**子智能体上下文隔离（`SubAgentMiddleware`）**、**渐进式技能（`SkillsMiddleware`）**、**跨会话长期记忆（`MemoryMiddleware` + `StoreBackend`）**以及**自评估质量闭环（`RubricMiddleware`）**，避免重复造轮子。

```mermaid
flowchart TD
    subgraph Triggers["触发源 (Triggers)"]
        WH["GitHub Webhook / 手动触发审查"]
        CRON["每日定时巡检 (Daily PR Patrol)"]
        UI_ACT["前端交互 (再次审查 / 冲突修复 / 追问)"]
    end

    subgraph ControlPlane["云端控制面 (FastAPI + Durable Queue + Postgres)"]
        AUTH["GitHub OAuth 登录与加密凭据库"]
        WSM["Workspace 生命周期管理器 (Active / Suspended 48h / Destroyed)"]
        GW["GitHub 安全网关 (Transport 级硬拦截 Merge 操作)"]
    end

    subgraph DeepAgentHarness["DeepAgents 核心引擎 (create_deep_agent v0.7.56)"]
        SUP["主控专家 Agent (Seata-Go Chief Reviewer)"]
        RUBRIC["RubricMiddleware (独立 Grader 审查质量门禁)"]
        
        subgraph SubAgents["专业子智能体集群 (Isolated Context Windows)"]
            SA1["Norms & Static Gate SubAgent (ASF 合规 / Go 1.20 / Lint)"]
            SA2["Tx Invariant SubAgent (2PC / AST / 锁 / 协议深度推演)"]
            SA3["E2E & Chaos Test SubAgent (仿 Samples 写集成与极端测试)"]
            SA4["CI & Conflict SubAgent (CI 日志归因 / 语义合并解冲突)"]
        end

        subgraph Backends["CompositeBackend 多路存储与沙箱路由"]
            B_WS["/workspace -> Per-PR 容器沙箱 (BaseSandbox + Git Worktree + Docker 侧车)"]
            B_SMP["/samples -> 只读最新 incubator-seata-go-samples 镜像"]
            B_SKL["/skills -> Seata-Go 渐进式领域技能包 (SKILL.md)"]
            B_MEM["/memories -> AsyncPostgresStore 跨 PR 演进记忆 (AGENTS.md)"]
        end
    end

    Triggers --> ControlPlane
    ControlPlane --> WSM
    WSM --> SUP
    SUP --> SA1 & SA2 & SA3 & SA4
    SA1 & SA2 & SA3 & SA4 --> Backends
    SUP <--> RUBRIC
    SUP --> GW
```

### 3.1 `CompositeBackend` 虚拟路径规划与权限隔离（`FilesystemPermission`）

通过 `CompositeBackend` 将不同生命周期的数据统一挂载给 `create_deep_agent`：
- **`/workspace/`（默认路由 -> `SeataContainerSandbox(BaseSandbox)`）**：当前 PR 的隔离执行工作区（含合并最新 `master` 后的代码、临时编写的集成测试、共享只读 `GOMODCACHE` 挂载与独立 `GOCACHE`）。
- **`/samples/`（只读 `FilesystemBackend`）**：与远端同步的最新 `incubator-seata-go-samples` 代码库，供 `E2E & Chaos Test SubAgent` 随时检索并复制 [integrate_test/at/batch](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go-samples/integrate_test/at/batch) 或 [saga/e2e](file:///Users/macbook/seata-go-reviewer/repos/incubator-seata-go-samples/saga/e2e) 的黄金断言模板。
- **`/skills/`（只读 `FilesystemBackend` + `SkillsMiddleware`）**：按模块按需披露，避免一次性塞爆 System Prompt：
  - `seata-at-sql-and-undo/SKILL.md`（AT 解析器、前后镜像、脏写校验、全局锁规则）
  - `seata-xa-driver-lifecycle/SKILL.md`（MySQL/PG/Oracle XA 与 `ShouldBeHeld` 连接池规则）
  - `seata-tcc-and-fence/SKILL.md`（TCC 二阶段与 `tcc_fence_log` 空回滚/防悬挂规则）
  - `seata-remoting-protocol-v1/SKILL.md`（Getty/gRPC、重连注册、Java TC 字节序协议对照表）
  - `seata-saga-statemachine/SKILL.md`（JSON 状态机、CEL 表达式、正向/补偿恢复策略）
  - `seata-asf-ci-norms/SKILL.md`（Go 1.20 红线、`release-note` 规范、`skywalking-eyes`、`goimports.sh`）
  - `seata-e2e-test-authoring/SKILL.md`（如何用 XID 轮询断言编写无抖动集成测试与故障注入测试）
  - `ai-era-go-code-smells/SKILL.md`（AI 生成 Go 代码常见并发、Context 丢失、Error 吞没与冗余抽象检测）
- **`/memories/`（持久化 `StoreBackend` + `AsyncPostgresStore`）**：存储仓库级长期演进记忆（例如近期已知的 Flaky 测试特征、社区 Reviewer 标记过的误报规则、最近的架构重构约定），让 Agent 越审越准。
- **`FilesystemPermission` 硬约束**：声明式禁止任何 Agent 写入 `/skills/**` 与 `/samples/**`；在普通 Review 模式下禁止推送远端分支；在冲突解决模式下仅允许在临时分支写入并通过 `interrupt_on` 触发人工确认。

### 3.2 四大专业 SubAgent 协同与端到端 / 极端边界测试策略

主控 Agent 首先读取 PR 元数据、关联 Issue、变更文件列表与 GitHub CI 状态，制定 `TodoList` 审查计划，随后按需并行委派四个 `SubAgent`（各自拥有独立上下文窗口，避免几万行测试日志污染主控上下文）：

1. **`norms-and-static-auditor`**：
   - 检查 PR 标题（是否含 `[WIP]`）、PR 正文 ```` ```release-note ```` 语法、是否违规触碰 `changes/`。
   - 在 Go `1.20.14` 工具链下执行 `go build ./...`、`GOOS=linux GOARCH=riscv64 go build ./...`、`go vet ./...`、`golangci-lint run`、`license-eye header/dependency check` 及三段式 `goimports` Diff 检查。
2. **`tx-invariant-reviewer`**：
   - 按变更目录动态加载对应领域的 `SKILL.md`（如改动 `pkg/datasource/sql` 自动加载 `seata-at-sql-and-undo`）。
   - 追踪完整跨包调用链（而非仅看 Diff 上下 3 行），专门猎杀上述 15 类分布式事务状态机漏洞与 AI 代码幻觉。
3. **`e2e-and-chaos-engineer`（核心杀手锏）**：
   - **第一层（并发与竞态压测）**：针对变更包运行或补充单测，强制开启 `go test -race -count=20` 验证并发安全（坚决不使用 `gomonkey`）。
   - **第二层（仿 Samples 端到端集成测试）**：在工作区沙箱的专属隔离容器网络中拉起 `seata-server` + `mysql:8.0.32`（及按需拉起 `postgres` 或双 MySQL XA 实例），参照 `integrate_test/at/batch` 模板，动态生成针对本次 PR 改动点的独立 E2E 测试程序（通过 `replace seata.apache.org/seata-go/v2 => /workspace/repo` 指向当前合并工作区），验证：**Phase-1 本地提交 -> `undo_log` 落库 -> Phase-2 全局提交后 `undo_log` 异步清理归零 / 全局回滚后业务数据精确恢复至基线**。
   - **第三层（极端情况与混沌边界测试）**：针对 PR 修改路径主动构造反例：
     - *数据边界*：`NULL` 列、复合主键、`DECIMAL` 高精度、关键字转义列名、空结果集、超大包/截断字节流。
     - *时序与故障边界*：二阶段回滚前模拟第三方并发修改触发 `SQLUndoDirtyError`；并发双全局事务争抢同一主键触发全局锁退避；TCC 模拟 Cancel 先于 Try 到达（空回滚 + 防悬挂拦截，且强制使用带 `UNIQUE KEY ux_undo_log` 的生产级表结构）；利用 `docker pause/restart seata-server` 或 Toxiproxy 注入网络延迟/断连，验证 RM 资源重注册与 Future 超时清理。
4. **`ci-and-conflict-specialist`**：
   - 拉取当前 PR 所有 GitHub Actions Check Runs 的状态与失败步骤日志，交叉比对本地复现结果，精准定位 CI 红灯根因（代码 Bug / 环境配置 / 历史偶发抖动）。
   - 当检测到与最新 `master` 存在冲突时，负责语义化合并消解与编译测试验证。

### 3.3 `RubricMiddleware`：防止“水评”的终极质量门禁

在 `create_deep_agent` 中挂载 `RubricMiddleware(max_iterations=3)`，注入《Seata-Go 首席维护者评分量表》：
- 每个 P0/P1 问题是否都有明确的 `文件路径:行号` 及可复现的故障推导或测试日志？
- 涉及核心事务路径的改动，是否真实执行了单测/`-race`/集成测试（或给出了无法执行的明确证据）？
- 是否检查了 ASF 许可证、`changes/` 禁令与双语 `release-note`？
- 是否给出了结构化的**合并建议等级（Merge Verdict）**且未包含任何越权合并指令？
若独立 Grader 模型发现某项未达标（如只口头怀疑某处 SQL 解析有问题却没跑测试验证），直接打回 `needs_revision`，驱使主 Agent 补齐实测证据后再输出最终报告。

---

## 四、 Git 同步、隔离工作区与“挂起 / 激活 / 48h & 合并销毁”生命周期设计

完全按照你的设想，每个 PR 拥有自己独立、可休眠唤醒、带自动回收的云端工作区：

### 4.1 极速最新主分支同步与工作区创建流水线

1. **宿主机共享裸仓库镜像池（Bare Mirror Pool）+ 共享只读 Go 模块缓存**：
   - 节点维护 `incubator-seata-go.git`（bare）和 `incubator-seata-go-samples.git`（bare），以及预热的只读 `GOMODCACHE` 基础层。
2. **每次 Review 启动前强制同步最新基线**：
   - 执行 `git fetch --prune origin` 确保本地 `master` 与 `apache/incubator-seata-go:master` 毫秒级对齐，同时拉取目标 PR 引用 `git fetch origin pull/<PR_NUMBER>/head:refs/remotes/origin/pr/<PR_NUMBER>`。
3. **新建隔离 Workspace 并合并最新主分支**：
   - 通过 `git worktree add --detach /workspaces/ws-<tenant>-pr-<num> origin/master` 秒级创建工作树（无需重复克隆几十 MB 对象）。
   - 在该工作树内执行 `git merge --no-commit --no-ff origin/pr/<PR_NUMBER>`（或提交到临时本地验证分支 `review/pr-<num>-<sha>`）：
     - **若无冲突**：Agent 审查与测试的是**“PR 合入最新 `master` 后的真实化学反应状态”**（能捕获那些 PR 分支单独跑能过、但最新 `master` 改了接口签名后合入即炸的隐蔽破坏！）。
     - **若有冲突**：立即记录冲突文件清单与冲突块，唤醒 `ci-and-conflict-specialist` 生成冲突解决方案并展示在前端，同时可降级在 `PR Head` 上先行完成其余静态与逻辑审查。

### 4.2 Workspace 状态机：挂起（Suspend）、再次审查激活（Reactivate）与销毁（Destroy）

```mermaid
stateDiagram-v2
    [*] --> PROVISIONING: 触发 PR 审查
    PROVISIONING --> ACTIVE: git fetch 最新 master + 创建 worktree + 启动沙箱容器
    ACTIVE --> SUSPENDED: Review 完成 (立即销毁 TC/DB 侧车 + 暂停/停止主容器 + 保留磁盘与 Checkpoint)
    
    SUSPENDED --> REACTIVATING: 用户点击“再次审查” / 追问 / 请求解冲突 (重置计时器)
    REACTIVATING --> ACTIVE: 秒级唤醒容器 + git fetch 最新 master & PR 新提交 + 恢复热缓存
    
    SUSPENDED --> DESTROYING: 收到 GitHub PR Merged 事件
    SUSPENDED --> DESTROYING: 挂起满 48h 无再次审查操作 (TTL 到期)
    
    DESTROYING --> DESTROYED: git worktree remove + 清理容器卷 (审查报告/日志/Trace 永久保留在 DB/S3)
    DESTROYED --> PROVISIONING: 48h 销毁后若用户再次手动发起审查 (从镜像与 DB Checkpoint 无缝重建)
```

- **为什么“挂起（SUSPENDED）”设计极其划算？**
  - **算力零占用**：Review 一结束，立即 `docker compose down -v` 回收高内存的 Java Seata Server（TC）和 MySQL 侧车容器，并对主沙箱容器执行 `stop`（或 OpenSandbox/Daytona `pause/stop`），此时 **CPU 与内存占用降为 `0`**，仅保留数以百 MB 计的 OverlayFS / Worktree 目录（含已编译好的 `GOCACHE` 和 Agent 刚为该 PR 编写的专属集成测试代码）及 PostgreSQL 中的 LangGraph `thread_id` 状态快照。
  - **再次审查秒级热启动**：48 小时内只要你在前端点击“再次审查”（或作者推了新 Commit 后你点复审），工作区直接唤醒，拉取最新 `master` 与 PR 增量 Commit，复用刚才写好的集成测试和热编译缓存，几秒内开始增量验证，验证完再次挂起并**刷新 48h 倒计时**。
  - **双重自动销毁保障**：
    1. **事件驱动即时销毁**：监听 GitHub Webhook `pull_request` (`action == "closed"` 且 `merged == true`，也可配置关闭即回收) 或定时巡检发现已合并，立即触发销毁。
    2. **48h TTL 兜底回收**：基于持久化定时任务 / Janitor 协程扫描 `suspended_at < now() - 48h` 的工作区自动彻底清理磁盘与 worktree，杜绝云端僵尸磁盘堆积。

---

## 五、 GitHub 账号登录、每日巡检解冲突与“绝对禁止合并 MR”安全架构

### 5.1 为什么必须采用 GitHub OAuth App 登录（针对 `apache/*` 仓库的关键洞察）

`apache/incubator-seata-go` 隶属于 **Apache Software Foundation (`apache`) 组织**。普通 Committer 或贡献者**无法在 `apache` 组织后台安装自定义第三方 GitHub App**（需 ASF Infra 严格审批）。
- 采用 **GitHub OAuth App** 登录（申请 `public_repo` / `repo`, `read:user`, `workflow` scope）：
  - 你用自己的 GitHub 账号一键 OAuth 登录，服务端获得经 KMS / `AES-256-GCM` 信封加密存储的 User OAuth Token。
  - 服务天然继承你账号在 `apache/incubator-seata-go` 及个人 Fork 仓上的合法权限（以你的账号身份发表专业 Review 评论、给开启了 `maintainer_can_modify` 的 PR 分支推送冲突修复或创建冲突修复 PR、重跑失败的 Actions Workflow）。

### 5.2 四层物理级“禁止直接合并 MR”防线（Zero-Trust No-Merge Guardrail）

虽然你的 OAuth Token 在 GitHub 侧可能拥有 Committer 合并权限，但我们在架构上确保 **Agent 永远不可能执行合并操作**（即使遭遇恶意 PR 描述的 Prompt Injection 攻击也无法绕过）：

1. **沙箱凭据物理隔离**：用户的 GitHub OAuth Token **绝不注入** DeepAgents 的代码执行沙箱容器（环境变量、文件系统、Git remote credential 中均无此 Token；公开代码拉取走匿名 HTTPS 或只读镜像池）。沙箱内的 `execute` 工具哪怕被恶意测试代码劫持，也拿不到任何写权限凭据。
2. **工具集能力裁剪（Capability Absence）**：向 `create_deep_agent(tools=...)` 暴露的 GitHub 工具仅限白名单只读查询与评论/分支提案工具，**根本不存在 `merge_pr` 或通用 HTTP 请求工具**。
3. **控制面 `GitHubSafetyGateway` 传输层硬拦截（Transport-Level Deny Policy）**：
   后端唯一的 GitHub 客户端封装自定义 `httpx.AsyncBaseTransport` 拦截器，在字节发往 `api.github.com` 前做硬编码路由拒绝：
   - 无条件阻断 `PUT /repos/{owner}/{repo}/pulls/{pull_number}/merge`
   - 无条件阻断 GraphQL `mergePullRequest` / `enablePullRequestAutoMerge` 变更
   - 无条件阻断向受保护目标分支（`master`, `main`, `1.*`, `2.*`）的任何 `git push` 或 Git Refs API 写入
4. **前端合并建议看板（Merge Readiness Verdict UI）**：
   Agent 只输出五级合并建议与多维评分卡，在我们的 Web 前端醒目展示（并可选一键同步为 GitHub PR `COMMENT` 综述）：
   - `READY_TO_MERGE`（全绿：逻辑严密、实测通过、符合 ASF 规范、CI 全绿、无冲突）
   - `READY_WITH_MINOR_NITS`（可合入，附非阻塞改进建议）
   - `NEEDS_AUTHOR_CHANGES`（发现明确 Bug / 事务边界漏洞 / 缺失关键测试 / 违反规范）
   - `CONFLICT_OR_CI_BLOCKED`（存在分支冲突或 CI 失败，附一键解冲突补丁/根因诊断）
   - `ARCHITECTURE_HIGH_RISK`（涉及二阶段协议不兼容或重大设计偏离，建议社区邮件列表/Issue 深入讨论）

### 5.3 每日自动巡检（Daily PR Patrol）与智能冲突解决

- **每日巡检引擎**：支持租户自定义 Cron（如每天 `09:00 UTC+8`），使用当前登录用户的 GitHub Token 扫描所有 Open PR：
  - 检测随 `master` 推进新产生冲突（`mergeable_state == "dirty"`）的 PR；
  - 检测新提交未审查、CI 挂掉无人跟进、缺失 `release-note` 代码块、长期卡在某项检查的 PR；
  - 自动生成《每日 Seata-Go PR 巡检日报》，对高优/新冲突 PR 自动预热工作区完成诊断。
- **人性化冲突解决闭环（已确认方案：`git apply` 标准补丁块 + 消解指引）**：
  - Agent 在隔离工作区执行 `git merge origin/<base>` 冲突分析，结合两边 Git Blame 意图消解冲突，并自动运行 `sh goimports.sh` + `go build ./...` + 关联包 `go test -race` **实测验证消解后代码可编译且测试通过**。
  - 在 Web 前端并排展示冲突消解 Diff 与验证通过徽章；点击确认后，以你的 GitHub 账号在 PR 评论区发布**可直接执行的标准 `git apply` 补丁块 + 逐文件冲突消解指引**（零侵入作者 Fork 分支历史，且不受 `maintainer_can_modify` 权限限制）。

---

## 六、 云端服务生产级特性设计（并行、多租户、稳定性、效果与全链路 Trace）

### 6.1 并行能力（Parallelism）
- **跨 PR 水平并行**：API 层无状态，任务进入异步队列，由多个 Worker 节点并行消费不同 PR 的审查任务。
- **单 PR 内垂直并行**：主控 DeepAgent 并行调度静态合规检查、代码逻辑审查、CI 日志分析与集成测试构建。
- **端口零冲突沙箱拓扑**：以往本地跑 `seata-go-samples` 最大的痛点是写死了宿主机 `8091`（TC）和 `3306`（MySQL）端口，无法并行跑两个 PR 的集成测试！我们的每个 PR 工作区运行在**各自独立的容器网络命名空间（Per-Workspace Isolated Network / Pod）**中，内部依然使用标准 `127.0.0.1:8091` 和 `127.0.0.1:3306`，10 个 PR 同时跑 AT/TCC/XA/Saga E2E 集成测试互不干扰！

### 6.2 多租户与安全隔离（Multi-Tenancy & Security）
- **租户数据隔离**：PostgreSQL 核心表（`users`, `github_credentials`, `workspaces`, `review_runs`, `review_findings`, `patrol_reports`）开启 `tenant_id` / `user_id` 作用域隔离（配合 Postgres Row-Level Security）；`AsyncPostgresStore` 按 `(tenant_id, repo_full_name)` 划分 Memory Namespace。
- **配额与限流治理**：
  - 按每用户的 GitHub OAuth Token 独立核算 GitHub API 速率预算（`5,000 req/hr/user`），配合 Redis/内存 ETag 条件请求缓存（`If-None-Match` 命中 `304` 不扣配额！）。
  - 支持平台托管模型配额 + 租户自带 API Key（BYOK：Anthropic / OpenAI / Gemini）。
- **不可信 PR 代码沙箱加固**：任何外部 PR 都可能包含恶意 `init()` 或 `TestMain` 代码。沙箱容器默认 `--cap-drop=ALL`、非特权用户、限制 CPU/Memory/PIDs quota、禁止访问云厂商 IMDS (`169.254.169.254`) 与内网控制面数据库，外网出口仅放行 Go Proxy / GitHub 只读域名（测试执行阶段甚至可完全断外网，因为 `GOMODCACHE` 已提前预热）。

### 6.3 稳定性（Stability & Durable Execution）
- **断点续跑（Crash Recovery）**：依托 LangGraph `AsyncPostgresSaver` 每步自动落盘 Checkpoint（得益于 `DeepAgentState` 的 `DeltaChannel` `O(N)` 增量存储）+ 持久化工作流引擎。哪怕 Worker 容器在跑了 5 分钟 E2E 测试后因节点抢占重启，新 Worker 也能从最后一步 Tool Call 原地恢复，无需重头消耗 Token。
- **多层容错中间件**：在 `create_deep_agent` 中标配 `ModelRetryMiddleware`（指数退避应对 429/529）、跨厂商 Fallback 模型、`ToolErrorMiddleware` + `ToolRetryMiddleware`，以及单次 Review 硬超时与最大步数（`recursion_limit`）熔断。

### 6.4 审查效果持续进化（Effectiveness & Evaluation）
- **反馈闭环学习**：前端每个问题卡片支持你标记 `采纳并发布到 GitHub` / `编辑后发布` / `误报（忽略）`。被标记为“误报”的模式会自动提炼写入该租户/仓库的 `/memories/AGENTS.md`，下次审查自动规避同类噪音。
- **离线基准评测集（Golden Benchmark Suite）**：从 `incubator-seata-go` 真实历史 Bugfix PR（如 `#1161` 嵌套事务、`#1163` Getty 阻塞、`#1191` UPDATE JOIN、`#1197` XA 空指针、`#1202` TCC false 返回值、`#1216` 重连重注册、`#1227` 方言资源绑定）回退到修复前版本构造评测集，量化追踪每次 Prompt / Skill 升级后的**缺陷召回率（Recall）**与**有效意见精确率（Precision）**。

### 6.5 双层全链路可观测性（End-to-End Trace）
1. **产品前端实时可视化 Trace（面向使用者的白盒体验）**：
   利用 LangGraph `astream(..., subgraphs=True, stream_mode=["messages", "updates", "custom"])` + SSE 实时推送到前端：你可以实时看到主 Agent 的 TODO 拆解、当前正在调用的 SubAgent、正在阅读的 Seata-Go 源码文件、沙箱终端里实时滚动的 `go test -race` 与 `seata-server` 容器日志，以及 `RubricMiddleware` 的打分重修过程。
2. **研发运维级 OpenTelemetry Trace（面向系统调优）**：
   无缝接入开源自托管 **Langfuse (MIT, OTel 原生)** 或 **LangSmith**，串联 `FastAPI 请求 / Cron 触发 -> Git Worktree 耗时 -> 主/子 Agent 树状调用图 -> 每次 LLM 调用的 Prompt Cache 命中率、Token 成本、延迟 -> 沙箱命令耗时分布`。

---

## 七、 开源优先选型对比矩阵（Reuse vs. Build）

遵循“成熟开源优先、不重复造低质轮子”原则，我们对各子系统当前最新开源生态进行了核验与取舍：

| 子系统 | 候选成熟开源方案（核验状态与协议） | 关键权衡（Tradeoffs） | 我们的决策（直接复用 / 薄封装 / 自研边界） |
| :--- | :--- | :--- | :--- |
| **1. 核心 Agent 运行时与编排** | • **`deepagents` (`v0.7.56`, MIT)** + `langgraph` (`v1.3.6+`, MIT)<br>• `qodo-ai/pr-agent` (MIT)<br>• `OpenHands` SDK (MIT) | `pr-agent` 仅做静态 Diff 提示词拼接，无多步沙箱集成测试与状态机推理能力；`OpenHands` 偏通用编码重前端耦合；`deepagents` 原生具备 `BaseSandbox`、`CompositeBackend`、`SubAgent`、`Skills`、`RubricMiddleware` 与 LangGraph 持久化。 | **直接复用 `deepagents` + `langgraph-checkpoint-postgres` (`v3.3.0`)**。绝不自研 Agent Loop、上下文压缩、技能加载与自评估循环。 |
| **2. 隔离沙箱与休眠/唤醒运行时** | • **方案 A：开源 `Alibaba OpenSandbox` / `Daytona` (Apache-2.0)**（`deepagents` 官方已内置 `langchain-daytona` 伙伴包！）<br>• **方案 B：基于 `docker` Python SDK + Sysbox / Rootless Docker 的薄 `BaseSandbox` 适配器** | `Daytona` / `OpenSandbox` 原生提供容器/MicroVM 生命周期 API（Create / Stop-Pause / Start-Resume / Destroy）与多节点调度，但独立部署多一个控制面组件；基于 `docker` SDK 实现 `BaseSandbox`（仅需实现 `execute` 和 `upload/download_files`，不到 200 行）单机/Docker Swarm 部署极简。 | **抽象统一的 `WorkspaceProvider` 接口，薄封装 `BaseSandbox`**：<br>• MVP/单机云主机：薄封装 **Docker Engine + `git worktree` + 隔离 Compose 网络**（零额外基础设施负担）；<br>• 多节点弹性扩容：无缝切换至 **`Daytona` (`langchain-daytona`) 或 `OpenSandbox` Kubernetes Runtime**。 |
| **3. 持久化任务队列与定时调度（巡检 + 48h 销毁）** | • **`DBOS` (`dbos-transact-py`, MIT)**（纯 PostgreSQL 驱动的持久化工作流与 Cron）<br>• **`Arq` / `Taskiq` (MIT)**（轻量 Asyncio + Redis 队列与 Cron）<br>• **`Temporal` (`temporalio`, MIT SDK)** | `Temporal` 最强但需额外运维重型 Temporal Server 集群；`Arq` 极轻但需额外引入 Redis 且无原生步骤级事务持久；**`DBOS`** 直接复用我们已有的 **PostgreSQL**（与业务表及 LangGraph `AsyncPostgresSaver` 同库不同 Schema），零额外中间件即可获得崩溃自愈工作流、并发队列限流、每日巡检 Cron 与 48h 精确延迟销毁！ | **推荐直接复用 `DBOS` (`dbos-transact-py`) + PostgreSQL**（若团队已有 Redis 偏好也可选 `Taskiq`/`Arq`）。省去运维 Redis/RabbitMQ/Temporal 集群的复杂度。 |
| **4. GitHub 认证、API 与 Diff 解析** | • **`githubkit` (MIT)**（现代全异步 `httpx` + 完整强类型 GitHub REST/GraphQL SDK）<br>• `PyGithub` (LGPL)<br>• `unidiff` (MIT) + `tree-sitter-go` (MIT) | `PyGithub` 偏同步且为 LGPL；`githubkit` 基于 `httpx` 原生支持异步且极易注入自定义 `AsyncBaseTransport` 实现**传输层物理阻断 Merge API**！`unidiff` + `tree-sitter-go` 可精准定位变更所在 Go 函数/结构体签名。 | **直接复用 `githubkit` + `unidiff` + `tree-sitter-go`**；在其上**薄封装 ~120 行 `NoMergeGuardTransport`** 实现绝对禁止合并的安全网关。 |
| **5. 全链路 Trace 与可观测性** | • **Langfuse (`v5` Python SDK, MIT 开源可私有化部署，基于 OpenTelemetry)**<br>• **LangSmith**（LangChain 官方 SaaS，零运维开箱即用） | LangSmith 对 DeepAgents/LangGraph 兼容性 100% 且零部署成本，但数据在云端 SaaS；Langfuse 完全 MIT 开源可与我们的服务一起 Docker/K8s 私有化部署，且兼容标准 OTel。 | **采用标准 OpenTelemetry + Callback 双通道**：默认开箱支持 **LangSmith**（配一行 API Key 即可）与私有化 **Langfuse**，绝不自研底层 Trace 存储引擎；前端仅渲染面向业务的用户态实时步骤流。 |
| **6. Web 前端与 PR Diff 代码审查交互** | • **Next.js (App Router, MIT) + Tailwind + shadcn/ui (MIT)**<br>• **`@git-diff-view/react` (MIT)**（支持 Split/Unified 视图、Web Worker 大 Diff 高亮及行内评论 Widget）<br>• TanStack Query + SSE | 自研 GitHub 级代码 Diff 分栏渲染和行号锚定极易踩坑；`@git-diff-view/react` 原生支持 React 19、大文件流畅渲染与 `renderWidgetLine` 行内 AI 审查卡片挂载。 | **直接复用 Next.js + `shadcn/ui` + `@git-diff-view/react`**；自研精力 100% 聚焦在 **Seata-Go 合并建议评分看板、实时审查沙箱终端流、冲突消解预览台与每日巡检大盘**。 |

**真正属于我们高价值自研的核心（Custom Domain Core）**：
1. **Seata-Go 分布式事务专家知识库与 `SKILL.md` / `Rubric` 体系**（15 大不变量、AT/XA/TCC/Saga/Protocol 审查规则、AI 代码坏味道识别）。
2. **跨仓动态集成测试与极端边界/混沌测试生成器**（自动联动 `seata-go` PR 工作区与 `seata-go-samples` Docker 拓扑）。
3. **PR 工作区生命周期控制器**（最新 `master` 预合并、挂起休眠零算力驻留、复审热唤醒、合并或 48h 自动销毁）与 **零信任禁合并 GitHub 网关**。

---

## 八、 前后端产品形态规划

### 8.1 Web 前端核心视图
1. **GitHub 一键登录与多租户空间切换**：展示当前绑定的 GitHub 身份、仓库权限状态（清晰标注 `Merge Permission: Blocked by System Policy` 安全锁徽章）、API 速率余量与模型配置。
2. **PR 审查工作台（核心主界面）**：
   - **顶部合并建议横幅（Merge Verdict Banner）**：醒目给出 `是否建议合并` 的结论徽章 + 六维雷达/评分条（`分布式事务安全性`、`Go 1.20 与并发质量`、`ASF 合规与变更日志`、`单测与集成测试覆盖`、`CI 健康度`、`冲突状态`）。
   - **左/主栏 `@git-diff-view/react` 交互式代码审查视图**：将 Agent 发现的 P0/P1/P2 问题精准锚定到对应代码行，附带**故障推演时序、修复代码建议（Suggested Change）**，支持勾选单条或批量一键以你的 GitHub 账号同步发布到 GitHub PR（`COMMENT` / `REQUEST_CHANGES`）。
   - **右栏实时 DeepAgent 执行追踪与沙箱控制台**：实时展示主/子 Agent 思考过程、当前激活的 Seata-Go Skill、**动态编写的集成测试源码及其在 Seata TC + MySQL 容器中的真实运行输出**，以及右上角的 **Workspace 状态胶囊**（`Active` / `Suspended (剩余 43h 12m)` / `再次审查唤醒` / `立即销毁`）。
3. **冲突消解与 CI 诊断中心**：针对有冲突的 PR，可视化对比冲突消解前后的三方 Diff 与本地编译/单测验证结果，提供经过 `interrupt_on` 保护的“推送修复 / 生成补丁评论”按钮。
4. **每日巡检大盘（Daily Patrol Dashboard）**：时间轴展示每日自动巡检简报、全仓待审 PR 风险排行、新出现冲突提醒与历史审查准确率统计。

---

## 九、 已对齐决策深化：轻量开源沙箱专项对比、`sub2api` 原生集成与通用平台 + Skill Pack 架构

基于我们已确认的 6 项核心决策（前端预览后一键发布 GitHub、`git apply` 补丁块解冲突、`DBOS + PostgreSQL`、双通道 Trace + `sub2api` 网关、通用多仓平台 + Seata-Go 首席领域专家套件），本节针对**轻量开源沙箱深度选型**、**`sub2api` 协议优化**与**工程蓝图**给出精确设计。

### 9.1 轻量且强大的开源沙箱方案专项对比（6 大候选横向实测调研）

我们的审查沙箱有一个比普通 Python Code Interpreter **硬核得多**的约束：不仅要跑 Go `1.20 / 1.25` 编译和 `-race` 单测，还必须在**不把宿主机 `docker.sock` 暴露给不可信 PR 代码**的前提下，支持**多容器 E2E 集成测试拓扑**（如 `seata-server:8091` + `mysql:3306` + `postgres:5432` 或双 MySQL XA 并发零端口冲突）以及 **`Active -> Suspended (0 CPU/RAM) -> Reactivate (<1s) -> 48h/Merge Destroy`** 生命周期。

| 开源沙箱方案 | 协议与底层机制 | 单机轻量化程度 | 多容器 E2E（TC + MySQL）支持 | 挂起(0算力)/热唤醒/销毁 | 关键踩坑与约束 | 适配度评级 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1. `Alibaba OpenSandbox`** (`alibaba/OpenSandbox`) | **Apache-2.0**<br>Go `execd` 守护进程 + Docker / K8s Runtime（支持 Kata/Firecracker/gVisor）+ 原生 Egress 防火墙 | ⭐⭐⭐⭐<br>单机 `pip install opensandbox-server` 即可跑 Docker Runtime；未来无缝升 K8s | ⭐⭐⭐☆<br>单沙箱单容器；需由控制面在同一隔离 Docker 网络拉起 `seata-server/mysql` 侧车 | ⭐⭐⭐⭐<br>K8s 支持 OCI Rootfs 快照挂起；Docker 侧配合外挂 Volume + 容器 `stop/start` 实现 0 算力挂起 | Docker 模式下 `pause` 不含外部挂载卷快照（但外挂 Per-PR Worktree 卷天然持久化，反而是优势）；多维护 1 个 `opensandbox-server` 进程 | **⭐⭐⭐⭐⭐（云端生产 & K8s 演进首选）** |
| **2. `Docker Isolated-Pod` + 可选 `Sysbox`** (`nestybox/sysbox`, Apache-2.0) | **Apache-2.0**<br>利用 Docker 原生 `--network=container:<pause>` 模拟 K8s Pod 共享 `127.0.0.1` + 薄封装 `deepagents.BaseSandbox` (~180 行) | ⭐⭐⭐⭐⭐<br>**零额外控制面**；仅需宿主机 Docker（Mac 开发与 Linux 生产 100% 同构） | ⭐⭐⭐⭐⭐<br>**完美原生支持**：工作区与 `seata-server` / `mysql` 侧车共享该 PR 专属 `127.0.0.1`（`samples` 零改造、10 PR 并发零端口冲突）；加装 `Sysbox` 还可免特权跑任意通用仓的 `docker compose` / `Testcontainers` | ⭐⭐⭐⭐⭐<br>挂起即 `rm -f` 侧车 + `docker stop` 主容器（0 CPU/RAM），唤醒 `docker start` 约 `300ms`，48h/合并 `rm -f` + `worktree remove` | 原生 `runc` 共享宿主机内核（通过 `--cap-drop=ALL` + non-root + seccomp + egress 网络策略加固；Linux 生产机加装 `Sysbox` 获得类 VM User-Namespace 隔离） | **⭐⭐⭐⭐⭐（单机/轻量化落地综合最强）** |
| **3. `Podman Rootless Pods`** | **Apache-2.0**<br>无守护进程（Daemonless）Rootless OCI Pod | ⭐⭐⭐⭐☆<br>原生 `podman pod create/stop/start/rm` | ⭐⭐⭐⭐⭐<br>原生 Pod 共享 `localhost`，完全 Rootless 无 root 守护进程 | ⭐⭐⭐⭐☆<br>支持 `pod stop/start` 与 CRIU checkpoint | Mac 本地开发需 Podman Machine 虚拟机，生态略小众于 Docker | **⭐⭐⭐⭐☆（Linux Rootless 极客之选）** |
| **4. `Daytona` OSS** (`daytonaio/daytona`) | **Apache-2.0**<br>`deepagents` 官方已维护 `langchain-daytona` | ⭐⭐☆<br>自托管需跑全套 API/Runner/Proxy/Registry/DB，偏重 | ⭐⭐⭐<br>单容器沙箱为主，多容器 E2E 仍需外部侧车或 DinD | ⭐⭐⭐⭐⭐<br>原生 ~90ms 创建、stop/start/archive | 相比 OpenSandbox 和原生 Docker，自建控制面运维偏重 | **⭐⭐⭐☆（适合直接买云端托管版）** |
| **5. `Microsandbox`** (`superradcompany/microsandbox`) | **Apache-2.0**<br>Rust `libkrun` 硬件级 MicroVM，无守护进程 | ⭐⭐⭐⭐<br>单二进制嵌入 SDK，<100ms 冷启 | ⭐⭐<br>严格单 VM 模型；挂载卷和端口映射在创建时锁死不可动态加侧车 | ⭐⭐⭐⭐<br>支持单实例内存快照，但多副本受限 | **致命云主机坑**：Linux 依赖 `/dev/kvm`，绝大多数标准云服务器（非裸金属）无嵌套虚拟化 KVM，无法启动！ | **⭐⭐☆（不适合普通云主机 + 多容器 E2E）** |
| **6. `SWE-ReX` / `agent-infra/sandbox`** | **MIT / Apache-2.0**<br>`SWE-ReX` 专注容器内 FastAPI Shell 代理；`AIO Sandbox` 打包 VNC/浏览器/VSCode | `SWE-ReX` 极轻；`AIO` 极重（数 GB 镜像） | ⭐⭐⭐<br>均非为多容器 E2E 编排设计 | ⭐⭐⭐<br>无内置挂起/TTL 生命周期 | `AIO` 过度臃肿（我们不需要浏览器 GUI）；`SWE-ReX` 缺少 Egress 防火墙与多容器 Pod 编排 | **⭐⭐⭐（`SWE-ReX` 执行协议思路可借鉴）** |

#### 🎯 沙箱最终推荐组合：双驱动 `SandboxProvider` 架构

```mermaid
flowchart LR
    CORE["DeepAgents BaseSandbox 接口 (execute / upload / download)"] --> PROV["WorkspaceRuntime 抽象层 (create / suspend / resume / destroy / sidecar_up / sidecar_chaos)"]
    PROV --> D1["Driver 1 (默认极简): Docker Isolated-Pod (+ Linux 生产可选 Sysbox OCI Runtime)"]
    PROV --> D2["Driver 2 (集群演进): Alibaba OpenSandbox (execd + Egress 防火墙 + K8s BatchSandbox)"]
```

- **为什么这套组合既轻又强？**
  1. **开发与单机云主机（Phase 1 立刻能跑）**：默认启用 **`Docker Isolated-Pod` Driver**（仅需 Docker，零额外平台组件）：
     - 每个 PR 启动 1 个 2MB 内存的 `pause` 网络容器占位隔离命名空间；
     - **工作区主容器**（`--cap-drop=ALL`, non-root, 无 `docker.sock`, 独立 `GOCACHE` + 只读 `GOMODCACHE`）挂载 `--network=container:<pause>`；
     - **受控 E2E 侧车工具**（`manage_test_env`）：由**可信控制面**按需把 `seata-server` / `mysql:8.0.32` / `postgres` 挂载进同一个 `<pause>` 网络命名空间，实现 `127.0.0.1:8091/3306` 零改动开箱即用 + 多 PR 并发零端口冲突 + `pause_tc`/`restart_tc` 混沌注入！
     - Linux 生产云主机只需一行安装开源 **`Sysbox` (`--runtime=sysbox-runc`)**，即可同时获得 **User-Namespace 类 VM 强隔离** 与 **通用仓库无特权内嵌 `docker compose` 能力**。
  2. **多节点 / K8s 弹性扩容（Phase 3 无缝升级）**：直接启用 **`Alibaba OpenSandbox` Driver**（Apache-2.0，Go `execd` + 内置 Egress 策略 + K8s `BatchSandbox` & `SandboxSnapshot`），上层 DeepAgents 与业务代码**一行不改**！

---

### 9.2 自建 `sub2api` 网关深度适配（保住 DeepAgents Prompt Cache & Harness Profiles！）

我们查阅了 `sub2api` 与 `deepagents._models` 源码，发现一个**能省下 70%–85% 审查 Token 成本的关键细节**：

- `sub2api` 同时原生转发 **Anthropic `/v1/messages`**、**OpenAI `/v1/chat/completions` & `/v1/responses`**、**Gemini `/v1beta`** 三套协议，且内置多号池健康检查与 **Sticky Session（会话粘性）**。
- **关键避坑**：千万不要把 Claude 模型走 `ChatOpenAI(base_url=sub2api)` 兼容模式！否则 `deepagents` 内部的 `get_model_provider(model)` 会识别为 `"openai"`，导致 `AnthropicPromptCachingMiddleware` 与 Claude 专属 `HarnessProfile` 全部静默失效！
- **正确接入方式（`ModelRouterFactory`）**：
  - 按模型家族实例化对应**原生 LangChain Client** 并指向 `sub2api` 的 `base_url`：
    - `claude-*` -> `ChatAnthropic(model=..., base_url=SUB2API_BASE_URL, api_key=...)`（完整保留 `cache_control` 断点 + `sub2api` 粘性会话路由，长上下文审查缓存命中率极高！）
    - `gpt-*` / `codex-*` -> `ChatOpenAI(model=..., base_url=f"{SUB2API_BASE_URL}/v1", api_key=...)`
    - `gemini-*` -> `ChatGoogleGenerativeAI(model=..., client_options={"api_endpoint": ...})`
  - **分层角色路由配置（支持全局默认 + 租户自定义 `sub2api` Key）**：
    - `chief_reviewer` & `tx_invariant_reviewer` -> 旗舰推理档位（如 `claude-sonnet` / `claude-opus` / `gpt-5`）
    - `norms_static_auditor` & `ci_log_summarizer` -> 高速性价比档位
    - `rubric_grader` -> 独立交叉评审模型档位（避免单一模型盲区）

---

### 9.3 通用多仓平台 + 可插拔领域专家套件（Skill Pack）架构

将系统清晰切分为**仓库无关的核心审查平台（Core Platform）**与**可热插拔的领域专家套件（Domain Skill Packs）**：

1. **通用仓库接入能力（Repo-Agnostic Core）**：
   - 登录用户可一键接入自己 GitHub 账号有权访问的**任意仓库**（`owner/repo`），配置审查触发模式（手动 / Webhook / 每日巡检 Cron）、目标分支、模型档位。
   - 对未绑定专属 Pack 的仓库，自动启用 **`packs/generic`**：自动探测项目语言（Go / Python / TS / Rust / Java）、读取仓库自带的 `CONTRIBUTING.md` / `.github/workflows/*` / `AGENTS.md` / Linter 配置，完成通用代码质量、单测执行、CI 诊断与 `git apply` 冲突消解。
2. **首席内置专家套件：`packs/seata-go`（自动绑定 `apache/incubator-seata-go` 及所有 Fork）**：
   - **Pack 清单 (`pack.yaml`)**：声明伴生样例仓（`apache/incubator-seata-go-samples` 只读挂载 `/samples`）、双 Go 版本沙箱镜像（`Go 1.20.14` + `Go 1.25.x` + `golangci-lint v1.51.0` + `license-eye` + `goimports`）、预置 5 套侧车 E2E 拓扑（`seata-at-mysql`, `seata-at-postgres`, `seata-xa-dual-mysql`, `seata-tcc-fence`, `seata-saga-e2e`）、8 个渐进式 `SKILL.md` 领域技能包（覆盖 15 大分布式事务不变量与 ASF 门禁）以及首席维护者 `rubric.md`。
   - 未来扩展 `dubbo-go`、`seata-java`、`higress` 等仓库，只需新增一个 `packs/<repo-pack>/` 目录即可复用全部云端能力！

### 9.4 目标 Monorepo 工程目录规划（准备就绪）

```text
/Users/macbook/seata-go-reviewer/
├── apps/
│   ├── api/                        # FastAPI 控制面 + GitHub OAuth + Webhook + SSE 实时流 + DBOS 调度入口
│   ├── worker/                     # DBOS 持久化 Worker (消费审查任务 / 每日巡检 / 48h 销毁定时任务)
│   └── web/                        # Next.js (App Router) + shadcn/ui + @git-diff-view/react 前端审查台
├── packages/
│   ├── reviewer_core/              # 通用 DeepAgents 编排核心
│   │   ├── agent/                  # create_deep_agent 组装、SubAgents、RubricMiddleware、ModelRouterFactory(sub2api)
│   │   ├── sandbox/                # WorkspaceRuntime 抽象 + DockerIsolatedPodSandbox + OpenSandbox 驱动 + GitWorktreeManager
│   │   ├── github_gateway/         # githubkit + NoMergeGuardTransport (物理阻断 Merge) + CI 感知 + git apply 补丁生成器
│   │   ├── persistence/            # PostgreSQL Schema (SQLAlchemy/Alembic) + AsyncPostgresSaver + AsyncPostgresStore + DBOS
│   │   └── observability/          # OpenTelemetry + Langfuse(MIT)/LangSmith 双通道 + 前端 SSE Event Bus
│   └── pack_sdk/                   # Skill Pack 加载器与校验规范 (pack.yaml -> Skills / Sidecar Profiles / Rubric)
├── packs/
│   ├── generic/                    # 通用多语言仓库审查套件
│   └── seata-go/                   # 内置首席分布式事务专家套件
│       ├── pack.yaml               # 声明 samples 伴生仓、工具链镜像、侧车拓扑与匹配规则
│       ├── Dockerfile.sandbox      # Go 1.20.14 + Go 1.25.x + golangci-lint v1.51.0 + license-eye + goimports
│       ├── rubric.md               # Seata-Go Chief Maintainer RubricMiddleware 验收标准
│       ├── env_profiles/           # seata-at-mysql / xa-dual-mysql / tcc-fence / saga-e2e 侧车编排模板
│       └── skills/                 # 8 个渐进式 SKILL.md (AT/XA/TCC/Saga/Protocol/ASF-CI/E2E/AI-Smells)
├── infra/
│   └── docker-compose.dev.yml      # 一键本地启动 PostgreSQL + Langfuse(可选) + API + Worker + Web
└── repos/                          # 本地只读学习参考仓 (incubator-seata-go & incubator-seata-go-samples)
```


---

## 十、 分阶段落地路线图（Implementation Roadmap）

- **Phase 1 — 核心引擎、安全网关、双驱动沙箱与 Seata-Go 专家套件（MVP 闭环）**
  - 初始化 Monorepo 脚手架（Python `uv` workspace + Next.js），搭建 PostgreSQL + `DBOS` + `AsyncPostgresSaver` + `AsyncPostgresStore` 统一数据层；
  - 实现 GitHub OAuth 登录、Token 信封加密存储与 **`githubkit` + `NoMergeGuardTransport` 物理禁合并网关**；
  - 实现 `WorkspaceRuntime` 抽象与默认 **`Docker Isolated-Pod` Driver**（共享裸仓库 `git worktree` 最新 `master` 合并、Per-PR `pause` 网络命名空间、受控 `seata-server` + `MySQL` 侧车与 `Active -> Suspended -> Reactivate / Merge或48h Destroy` 完整生命周期）；
  - 实现 `sub2api` 原生多协议 `ModelRouterFactory` + `deepagents` 主控与 4 大 `SubAgent` + `RubricMiddleware` + 完整的 **`packs/seata-go`**（8 个 `SKILL.md` + `rubric.md` + 双 Go 版本沙箱镜像 + 5 套 E2E 拓扑）与 **`packs/generic`**。
- **Phase 2 — Web 前后端审查工作台、CI 全感知、每日巡检与 `git apply` 冲突消解**
  - 实现 Next.js + `shadcn/ui` + `@git-diff-view/react` 交互式审查工作台：合并建议六维看板、行内审查卡片勾选后一键以个人 GitHub 账号发布、SSE 实时白盒步骤与沙箱终端流、Workspace 挂起倒计时与“再次审查”热唤醒按钮；
  - 落地 GitHub Actions CI 失败日志深度归因、每日定时自动巡检大盘、语义化冲突消解验证与 `git apply` 补丁块评论生成。
- **Phase 3 — 弹性集群沙箱、双通道 Trace 演进与基准评测闭环**
  - 扩展 `Alibaba OpenSandbox` 驱动（支持 K8s `BatchSandbox` / `SandboxSnapshot` 与 Egress 策略）及 Linux 生产机可选 `Sysbox` 无特权内嵌 Compose 支持；
  - 接入 Langfuse (MIT, OTel) 全链路耗时/Token/Prompt Cache 看板、前端“误报标记 -> 自动更新 `/memories/AGENTS.md`”自学习闭环，以及基于 Seata-Go 历史真实 Bugfix PR 的离线回归评测集。
