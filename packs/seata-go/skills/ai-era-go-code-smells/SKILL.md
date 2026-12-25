---
name: ai-era-go-code-smells
description: Detect AI-generated Go code pitfalls specific to Go 1.20 infrastructure repositories (stdlib hallucinations, loop-var captures, swallowed errors, context drops, fake mocks, and over-engineered abstractions).
license: Apache-2.0
metadata:
  path_triggers:
    - "**/*.go"
---

# AI-Era Go Infrastructure Code Smell Detection Skill

## High-Signal AI-Generated PR Traps in Seata-Go
1. **Go 1.21–1.25 Feature Leaks into Go 1.20 Code**:
   - Importing `slices`, `maps`, `cmp`, `log/slog`, `iter`, `math/rand/v2`, calling `min()`/`max()`/`clear()`/`context.WithoutCancel()`, or writing `for i := range 10`.
   - **Go 1.20 Loop-Variable Capture Bug**: `for _, item := range items { go func() { process(item) }() }` is safe in Go 1.22+ **but IS A DATA RACE in Go 1.20** unless `item := item` or passed as parameter!
2. **Silent Global Transaction Escapes**:
   - Calling `db.Exec`/`db.Query`/`db.Begin` without `Context`, spawning goroutines with `context.Background()`, or sharing a mutable `*tm.ContextVariable` across concurrent goroutines.
   - Forgetting `defer rows.Close()` on `SELECT ... FOR UPDATE` (leaks `RowsCommitOnClose` connections & InnoDB locks).
3. **Error-Wrapping Contract Breakage**:
   - Replacing direct `*serr.SeataError` returns with `fmt.Errorf("...: %w", err)` without auditing callers for bare `err.(*serr.SeataError)` assertions.
   - Returning `nil` or logging-and-continuing on Phase-2 commit/rollback failures.
4. **Tautological / Brittle AI Tests**:
   - Tests that mock the exact buggy SQL string with `sqlmock` instead of asserting real `BeforeImage`/`AfterImage`/`undo_log` semantics.
   - Introducing `gomonkey/v2` patches, `time.Sleep` timing assumptions, or `go generate` drift (`stringer` enums like `DBType` missing newly added constants, #1252).
5. **Unbounded Concurrency & Memory**:
   - Unbuffered channels in network receive loops, unbounded goroutine spawning per RPC message, missing `ctx.Done()` select branches, or trusting untrusted wire-frame length prefixes to allocate `make([]byte, n)`.
