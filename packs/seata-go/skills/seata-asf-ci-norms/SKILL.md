---
name: seata-asf-ci-norms
description: Audit Apache Seata-Go ASF governance compliance, frozen changes/ policy, bilingual release-note fence, Go 1.20/riscv64 build gates, skywalking-eyes licenses, and 3-group goimports.
license: Apache-2.0
metadata:
  path_triggers:
    - "*"
---

# Apache Seata-Go ASF Governance & CI Parity Skill

## Mandatory Gates (Mirroring All 13 `.github/workflows/*.yml`)
1. **Frozen `changes/` Directory (`changelog-policy.yml`, Required ASF Check)**:
   - **ANY edit under `changes/` is a P0 CI blocker!** PRs must never touch `changes/dev.md` or `changes/dev_zh.md`.
2. **Bilingual `release-note` Fenced Block in PR Body**:
   - Must contain **exactly one** ```` ```release-note ```` block: either `NONE` or all three single-line keys `type:` (`feature|bugfix|optimize|test|docs`), `en:`, `zh:`.
   - User-breaking changes require `"action required"` in `en:` and explicit upgrade steps in both languages.
3. **WIP Blocker & Title Style (`labeler.yml`)**:
   - Reject titles matching `^\s*(\[WIP\]|WIP\b)` (case-insensitive) or label `do-not-merge/wip`.
4. **Go 1.20.14 Baseline & Cross-Compilation (`build.yml`, `go-vet.yml`, `golangci-lint.yml`)**:
   - Core module `seata.apache.org/seata-go/v2` pins `go 1.20`. Run with `$GO_PRIMARY_BIN` (`1.20.14`):
     - `go build -v ./...`
     - `GOOS=linux GOARCH=riscv64 go build -v ./...`
     - `go vet ./...`
     - `golangci-lint run --timeout=10m` (`.golangci.yml`: `bodyclose`, `rowserrcheck`, `sqlclosecheck`, `durationcheck`, `govet(shadow)`, `staticcheck`, `ineffassign`, `misspell`, `asciicheck`, `gofmt`).
5. **3-Group Imports (`goimports.sh`)**:
   - Always use `goimports -local seata.apache.org/seata-go/v2` (NEVER legacy `make format-import`!).
   - Order: (1) stdlib, (2) 3rd-party, (3) `seata.apache.org/seata-go/v2/...`.
6. **ASF Licenses & Actions Allowlist (`license.yml`, `.asf.yaml`)**:
   - New `.go` files MUST use `/* ... */` (`SlashAsterisk`) ASF Apache-2.0 header.
   - `pkg/datasource/sql/util/{convert,ctxutil,sql}.go` MUST retain Go Authors `BSD-3-Clause` header (`.licenserc-go-bsd.yaml`).
   - Any new `go.mod` dependency requires `license-eye dependency check`.
   - Any `.github/workflows/*` edit must only reference ASF-approved GitHub Actions (SHA-pinned where required, #1246).
7. **Anti-Flake & No-New-`gomonkey` Policy (`unit-test.yml`)**:
   - Run `go test -race -count=20` on modified packages; reject new `github.com/agiledragon/gomonkey/v2` usage.
