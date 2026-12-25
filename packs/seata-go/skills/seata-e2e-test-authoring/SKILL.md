---
name: seata-e2e-test-authoring
description: Author and execute sample-style end-to-end integration tests and extreme boundary/chaos tests against live Seata Server (TC) + MySQL/PostgreSQL sidecars using incubator-seata-go-samples templates.
license: Apache-2.0
metadata:
  path_triggers:
    - "pkg/datasource/**"
    - "pkg/rm/**"
    - "pkg/tm/**"
    - "pkg/remoting/**"
    - "pkg/saga/**"
    - "pkg/integration/**"
---

# Seata-Go Sample-Style E2E & Extreme Chaos Test Authoring Skill

## How to Wire a PR Checkout Against `/samples`
1. Use `manage_test_env(action="up", profile=...)` to launch an isolated sidecar topology on this workspace's dedicated `127.0.0.1` Pod network (`seata-at-mysql`, `seata-at-postgres`, `seata-xa-dual-mysql`, `seata-tcc-fence`, or `seata-saga-e2e`).
2. Create a temporary Go E2E harness under `/workspace/.review-e2e/` using `$GO_E2E_BIN` (`go1.25.0`) with:
   ```
   module seata-pr-e2e
   go 1.25
   require seata.apache.org/seata-go/v2 v2.0.0
   replace seata.apache.org/seata-go/v2 => /workspace/repo
   ```
3. Reference `/samples/integrate_test/at/batch/{main,managed,caller_owned}.go` as the **gold-standard assertion pattern**:
   - Use isolated deterministic PK ranges reset before each subtest (`DELETE ... WHERE id IN (...)`).
   - Capture `xid := tm.GetXID(txCtx)` inside `tm.WithGlobalTx`.
   - Assert in-flight local commit AND `SELECT COUNT(*) FROM undo_log WHERE xid = ?` == expected branch count.
   - **NEVER use flaky `time.Sleep(10s)`**: poll `waitForRows` and `waitForUndoLogCleanup(ctx, xid)` every `100ms` up to `15s` until:
     - On Global Commit: final rows committed AND `undo_log` count for `xid` drops to `0`.
     - On Global Rollback: rows restored to exact baseline AND `undo_log` count for `xid` drops to `0`.
4. **Schema Trap to Fix in Test Setup**:
   - Production `undo_log` uses `UNIQUE KEY ux_undo_log (xid, branch_id)` (required for Phase-2 anti-hanging barrier!). Ensure your test DDL creates `UNIQUE KEY ux_undo_log (xid, branch_id)`.
   - For TCC Fence tests, explicitly create `tcc_fence_log_test` using `/samples/tcc/fence/script/mysql.sql`.
5. **Boundary & Chaos Scenarios to Synthesize**:
   - **Dirty-write**: Mutate row outside global tx between Phase-1 local commit and Phase-2 rollback -> verify `SQLUndoDirtyError` triggers `BranchStatusPhasetwoRollbackFailedUnretryable`.
   - **Global lock conflict**: Run two concurrent `WithGlobalTx` goroutines updating/locking the same PK -> verify lock retry backoff and zero deadlock.
   - **TCC out-of-order**: Trigger `Rollback` before `Prepare` -> verify `status=4 (Suspended)` blocks subsequent late `Prepare` AND business rollback callback does not double-compensate.
   - **TC disconnect chaos**: Call `manage_test_env(action="chaos", chaos="restart_tc")` mid-run -> verify `SessionOpenHook` re-registers RM resources on the reconnected session.
6. Always clean up `/workspace/.review-e2e/` before completing conflict-resolution diff generation so temporary test harnesses never pollute PR patches!
