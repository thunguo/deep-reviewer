---
name: seata-tcc-and-fence
description: Audit Apache Seata-Go TCC Two-Phase Actions, BusinessActionContext propagation, and tcc_fence_log state machine (idempotency, empty rollback, and anti-hanging suspension).
license: Apache-2.0
metadata:
  path_triggers:
    - "pkg/rm/tcc/**"
    - "pkg/rm/two_phase.go"
---

# Seata-Go TCC & Anti-Hanging Fence Audit Skill

## Critical Invariants to Verify
1. **Single Local Transaction Atomicity (`tcc_fence_log` + Business SQL)**:
   - `tcc_fence_log` `INSERT`/`UPDATE` MUST commit inside the **exact same `*sql.Tx`** as the business DML. Reject any wrapper opening two separate transactions (`TargetTx` + `TargetFenceTx`) or shadowing `err :=` inside a `defer` rollback guard!
2. **Skip Business Callback on Empty Rollback & Duplicate Phase-2 Calls**:
   - `tcc_fence_log` status state machine: `1=Tried`, `2=Committed`, `3=Rollbacked`, `4=Suspended`.
   - **Empty Rollback**: when `RollbackFence` finds no row, it inserts `status=4 (Suspended)` and MUST instruct the caller to **skip executing business Rollback** (returning a boolean/sentinel, not blindly running `callback()` on `err == nil`).
   - **Idempotency**: duplicate `Commit` (`status==2`) or duplicate `Rollback` (`status==3` or `4`) MUST skip business logic and return success.
   - **Anti-Hanging**: when a late `Prepare` hits Duplicate Key `1062` against a `status=4 (Suspended)` row, it MUST abort and MUST NOT immediately enqueue that `Suspended` barrier for deletion!
3. **Honor `(false, nil)` from Phase-2 Actions (#1202)**:
   - If user `Commit` or `Rollback` returns `(false, nil)` OR `(any, err != nil)`, `TCCResourceManager` MUST report `BranchStatusPhasetwoCommitFailedRetryable` / `BranchStatusPhasetwoRollbackFailedRetryable`, never `Committed`/`Rollbacked`.
4. **Malformed `ApplicationData` Safety (#1167)**:
   - Untrusted/malformed JSON in TC `applicationData` must return an error gracefully without panicking the RM process.
5. **Fence Log Cleaner Error Handling (#1180)**:
   - Background cleaner transactions must check begin/commit/rollback errors and bound retry queues (`logCache`).
