---
name: seata-saga-statemachine
description: Audit Apache Seata-Go Saga StateMachine engine, JSON StateLang parsing, CEL expressions, LIFO compensation, retry BackoffRate, and DB persistence.
license: Apache-2.0
metadata:
  path_triggers:
    - "pkg/saga/**"
---

# Seata-Go Saga StateMachine Audit Skill

## Critical Invariants to Verify
1. **Retry `BackoffRate` & Timeout Units (#1254)**:
   - Verify retry definitions honor `BackoffRate` multiplier accurately and check unit conversions (milliseconds vs `time.Duration` nanoseconds — e.g., passing `time.Duration(1_800_000)` produces `1.8ms` instead of 30 minutes!).
2. **Reflection / Local Service Invoker Null Arguments (#1235)**:
   - When CEL/JSON input expressions evaluate to `nil` / zero values, verify Go reflection invoker passes typed zero `reflect.Value` (`reflect.Zero(paramType)`) instead of panicking on invalid `reflect.ValueOf(nil)`.
3. **LIFO Compensation & Status Decision**:
   - On failure routing to `CompensationTrigger` or TC `BranchRollback`, verify only `SU` forward states with `CompensateState` are compensated in strict LIFO order, recording `state_id_compensated_for`.
   - Check `RecoverStrategy == Forward` vs `Compensate` handling in `SagaResourceManager.BranchRollback`.
4. **Persistence & Concurrency**:
   - `seata_state_machine_inst` updates must preserve optimistic locking (`WHERE id = ? AND gmt_updated = ?`).
   - Verify `TransactionalHookManager` and `ServiceInvokerManagerImpl` accesses are properly synchronized under `-race` and `GlobalReport` errors are not silently swallowed.
5. **E2E Verification Pattern**:
   - Mirror `/samples/saga/e2e` (`seata_state_machine_inst` `status`/`compensation_status`/`is_running` + `seata_state_inst` ordered rows) with SQLite (`testdata/sql/saga/sqlite_init.sql`) for unit tests and `seata-saga-e2e` sidecar for E2E tests.
