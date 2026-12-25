---
name: seata-at-sql-and-undo
description: Audit Apache Seata-Go AT mode SQL parsing, BeforeImage/AfterImage, undo_log serialization & compression, dirty-write validation, global locks, and database/sql connection pool lifecycle.
license: Apache-2.0
metadata:
  path_triggers:
    - "pkg/datasource/sql/**"
    - "pkg/tm/**"
---

# Seata-Go AT Mode & Undo Log Invariant Audit Skill

## Critical Invariants to Verify on Every PR
1. **Per-Resource Dialect & Metadata Isolation (#1207, #1227)**:
   - Never introduce package-level singleton dialect or `TableMetaCache` state shared across different `resourceId`s (MySQL, PostgreSQL, MariaDB, Oracle can coexist in one process).
   - Check `TableMetaCache.GetTableMeta`: never hold an exclusive `sync.RWMutex` write lock across network `INFORMATION_SCHEMA` / `pg_catalog` I/O.
2. **Phase-1 Atomic Commit Ordering (`pkg/datasource/sql/tx_at.go`)**:
   - Strict sequence: `beforeCommit hooks` -> `BranchRegister` (acquire global lock on TC) -> `FlushUndoLog` **on the exact same local DB connection/transaction** -> `commitOnLocal` -> best-effort `BranchReport(PhaseoneDone)`.
   - On ambiguous transport error during `commitOnLocal`, invalidate the physical `driver.Conn` (`conn.invalidate()`) and wrap `driver.ErrBadConn` in `nonRetryableATError` so `database/sql` does not silently replay a committed write.
3. **SQL AST Parameter Extraction & Multi-Statement Traps (`pkg/datasource/sql/exec/at/`)**:
   - Audit `traversalArgs` for `*ast.ParenthesesExpr`, `*ast.RowExpr` (composite PK tuples), `*ast.SubqueryExpr`/`*ast.ExistsSubqueryExpr`, `BetweenExpr.Expr`, and `PatternInExpr.Sel`.
   - `INSERT ... ON DUPLICATE KEY UPDATE`: check `driver.ErrSkip` fallback when `interpolateParams=false`, verify mixed insert+update batches do not mark the whole undo log as `SQLTypeUpdate` (leaking inserted rows on rollback), and ensure `FOR UPDATE` + `TableMeta` are populated.
   - `MultiExecutor`: never rely on Go randomized map iteration order when pairing `beforeImages` with `afterImages`.
   - Updating PK columns must be rejected on BOTH MySQL and PostgreSQL.
4. **Dirty-Write Validation & `*serr.SeataError` Classification (`pkg/datasource/sql/at_resource_manager.go`, `undo/base/undo.go`)**:
   - Always use `errors.As(err, &seataErr)` — NEVER bare `err.(*serr.SeataError)`! Wrapping `SQLUndoDirtyError` with `fmt.Errorf("%w", err)` breaks bare assertions and causes TC to loop retries forever or receive a Phase-1 status code for a Phase-2 rollback.
   - Verify `undo_log` anti-hanging barrier: when Phase-2 `Undo` finds no `undo_log` row, it MUST insert `LogStatus = UndoLogStatusGlobalFinished (1)` relying on `UNIQUE KEY ux_undo_log (xid, branch_id)`.
   - Verify `undo.compress`: `FlushUndoLog` and `getRollbackInfo` MUST agree on actual compression bytes vs `compressorTypeKey` metadata!
   - Verify `BatchDeleteUndoLog` placeholder count matches argument count (do not pass comma-joined strings into multi-`?` `IN (?, ?)` clauses).
5. **Global Lock Conflict Retry (`select_for_update_executor.go`)**:
   - Retry loop MUST retry ONLY on `lockConflictError` (watch for inverted `if err == nil || errors.Is(err, lockConflictError) { break }`) and MUST `ROLLBACK TO SAVEPOINT` inside each failed iteration so local InnoDB locks are released while backing off.
6. **`RowsCommitOnClose` Connection & Lock Leaks (`rows_commit_on_close.go`)**:
   - Under AT autoCommit, `SELECT ... FOR UPDATE` defers `tx.Commit()` to `rows.Close()`. Verify every code path closes `rows` on error/early return.
7. **TM Nested Context & Canceled Phase-1 Context (`pkg/tm/transaction_executor.go`)**:
   - Nested `WithGlobalTx` must isolate `*ContextVariable` via `transferTx(ctx)` so outer `Launcher` role is never overwritten.
   - Phase-2 `Commit`/`Rollback` in `defer` must NOT fail before attempt #1 simply because Phase-1's `ctx` timed out/canceled (`backoff.New(ctx)` checks `ctx.Err() == nil`; also remember `backoff.MaxRetries == 0` means INFINITE retries!).
