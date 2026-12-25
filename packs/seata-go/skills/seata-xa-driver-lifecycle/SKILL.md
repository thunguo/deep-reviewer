---
name: seata-xa-driver-lifecycle
description: Audit Apache Seata-Go XA mode across MySQL, PostgreSQL, and Oracle drivers including ShouldBeHeld connection pinning, ResetSession detachment, and XA error classification.
license: Apache-2.0
metadata:
  path_triggers:
    - "pkg/datasource/sql/*xa*"
    - "pkg/datasource/sql/xa/**"
    - "pkg/datasource/sql/db.go"
---

# Seata-Go XA Mode & Driver Lifecycle Audit Skill

## Critical Invariants to Verify
1. **`ShouldBeHeld` Physical Connection Pinning (`conn_xa.go`, `db.go`, `xa_resource_manager.go`)**:
   - MySQL `< 8.0.29`, MariaDB, and Oracle require `XA COMMIT`/`XA ROLLBACK` on the **exact same physical TCP connection** that executed `XA PREPARE`.
   - In `XAConn.ResetSession`, verify `detachHeldConnection` safely dials a fresh replacement `driver.Conn` for `database/sql`'s pool while guarding `DBResource.keeper` with `keeperMu` against concurrent `xaTwoPhaseTimeoutChecker` sweeps.
   - Verify cleanup paths never trigger nil-pointer panics on cleaned-up `XAConn` handles (#1197) and do not leak orphaned held connections permanently.
2. **AutoCommit XA Queries & `driver.ErrSkip` Fallback**:
   - Verify `QueryContext` uses `RowsCommitOnClose` + `xaDeferredCommitTx` so `XA END` / `XA PREPARE` do not execute while unread rows occupy the MySQL wire buffer (`busy buffer` / `bad connection` #904).
   - Verify `driver.ErrSkip` executes prepared statements on the **same physical XA branch connection**.
3. **Database-Specific XA Quirks**:
   - **MySQL**: `XA RECOVER` returns `xid` as `[]byte` from `go-sql-driver/mysql` (#1144); Error `1399` (`XAER_RMFAIL`) must be classified accurately.
   - **PostgreSQL**: requires `max_prepared_transactions > 0`; verify `PostgresXAErrorClassifier.IsAlreadyEnded` handles SQLSTATE `42704` idempotently on retried Phase-2 calls.
   - **Oracle**: `DBMS_XA_XID` enforces `gtrid <= 64B` and `bqual <= 64B` (watch for long IPv6/hostname XIDs!), and `DBMS_XA.XA_END` rejects `TMFAIL` (`TMSUCCESS` must be used before rollback).
4. **Config Exportability**: Verify YAML/koanf config structs export all fields (unexported `xaConnConf` fields silently ignore YAML config!).
