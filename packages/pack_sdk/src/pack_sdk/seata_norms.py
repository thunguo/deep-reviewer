"""Deterministic Seata-Go & ASF governance, Go 1.20 compatibility, and static invariant validators."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

Severity = Literal["P0", "P1", "P2", "INFO"]


@dataclass(slots=True)
class StaticFinding:
    """Deterministic static governance or distributed-transaction invariant finding."""

    rule_id: str
    severity: Severity
    category: str
    title: str
    message: str
    file_path: str | None = None
    line: int | None = None
    suggestion: str | None = None
    evidence: str | None = None
    tags: list[str] = field(default_factory=list)


_WIP_TITLE_RE = re.compile(r"^\s*(\[WIP\]|WIP\b)", re.IGNORECASE)
_RELEASE_NOTE_FENCE_RE = re.compile(r"```release-note\s*\r?\n(.*?)```", re.DOTALL)
_ALLOWED_RELEASE_TYPES = frozenset({"feature", "bugfix", "optimize", "test", "docs"})

_GO121_PLUS_STDLIB_IMPORTS = {
    "slices": "Go 1.21+ stdlib package `slices` breaks go 1.20 build (incubator-seata-go requires Go 1.20.14).",
    "maps": "Go 1.21+ stdlib package `maps` breaks go 1.20 build.",
    "cmp": "Go 1.21+ stdlib package `cmp` breaks go 1.20 build.",
    "log/slog": "Go 1.21+ stdlib package `log/slog` breaks go 1.20 build.",
    "iter": "Go 1.23+ stdlib package `iter` breaks go 1.20 build.",
    "unique": "Go 1.23+ stdlib package `unique` breaks go 1.20 build.",
    "structs": "Go 1.23+ stdlib package `structs` breaks go 1.20 build.",
    "math/rand/v2": "Go 1.22+ stdlib package `math/rand/v2` breaks go 1.20 build.",
}

_GO121_PLUS_CALLS_RE = [
    (re.compile(r"\bcontext\.WithoutCancel\s*\("), "context.WithoutCancel was added in Go 1.21 and breaks Go 1.20."),
    (re.compile(r"\bcontext\.AfterFunc\s*\("), "context.AfterFunc was added in Go 1.21 and breaks Go 1.20."),
    (re.compile(r"\bfor\s+(?:[A-Za-z_]\w*\s*:=\s*)?range\s+\d+\b"), "`for range N` integer loop was added in Go 1.22 and breaks Go 1.20."),
    (re.compile(r"\bclear\s*\([^)]+\)"), "Builtin `clear()` was added in Go 1.21 and breaks Go 1.20."),
]

_BSD_GO_ALLOWLIST = frozenset(
    {
        "pkg/datasource/sql/util/convert.go",
        "pkg/datasource/sql/util/ctxutil.go",
        "pkg/datasource/sql/util/sql.go",
    }
)


def validate_changes_freeze(changed_files: list[str]) -> list[StaticFinding]:
    """Enforce changelog-policy.yml: PRs must never modify any file under changes/."""
    findings: list[StaticFinding] = []
    for path in changed_files:
        norm = path.lstrip("./")
        if norm.startswith("changes/") or norm == "changes":
            findings.append(
                StaticFinding(
                    rule_id="SEATA-NORM-001",
                    severity="P0",
                    category="asf_compliance",
                    title="Forbidden modification under frozen `changes/` directory",
                    message=(
                        f"PR modifies `{norm}`. Per `.github/workflows/changelog-policy.yml` (required check in `.asf.yaml`), "
                        "files under `changes/` are frozen and CI will block this PR. Revert edits under `changes/` and "
                        "document the release note inside the PR description's ```release-note block instead."
                    ),
                    file_path=norm,
                    line=1,
                    tags=["ci-blocker", "changelog-policy"],
                )
            )
    return findings


def validate_release_note_block(pr_body: str | None) -> list[StaticFinding]:
    """Validate exact parity with incubator-seata-go/.github/scripts/changelog.js."""
    body = pr_body or ""
    matches = _RELEASE_NOTE_FENCE_RE.findall(body)
    if len(matches) == 0:
        return [
            StaticFinding(
                rule_id="SEATA-NORM-002",
                severity="P0",
                category="asf_compliance",
                title="Missing ```release-note block in PR description",
                message=(
                    "`.github/workflows/changelog-policy.yml` requires exactly one ```release-note fenced block "
                    "containing either `NONE` or `type:` (`feature|bugfix|optimize|test|docs`), `en:`, and `zh:`."
                ),
                suggestion="```release-note\ntype: bugfix\nen: <English one-line summary>\nzh: <中文一行摘要>\n```",
                tags=["ci-blocker", "changelog-policy"],
            )
        ]
    if len(matches) > 1:
        return [
            StaticFinding(
                rule_id="SEATA-NORM-002",
                severity="P0",
                category="asf_compliance",
                title="Multiple ```release-note blocks in PR description",
                message=f"Found {len(matches)} ```release-note blocks; `changelog-policy.yml` requires exactly one.",
                tags=["ci-blocker", "changelog-policy"],
            )
        ]

    block = matches[0].strip()
    if block.upper() == "NONE":
        return []

    fields: dict[str, str] = {}
    for raw_line in block.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if ":" not in line:
            return [
                StaticFinding(
                    rule_id="SEATA-NORM-002",
                    severity="P0",
                    category="asf_compliance",
                    title="Malformed line in ```release-note block",
                    message=f"Invalid release-note line `{line}`. Expected `type:`, `en:`, and `zh:` or `NONE`.",
                    tags=["ci-blocker", "changelog-policy"],
                )
            ]
        key, val = line.split(":", 1)
        fields[key.strip().lower()] = val.strip()

    findings: list[StaticFinding] = []
    rel_type = fields.get("type", "").lower()
    if rel_type not in _ALLOWED_RELEASE_TYPES:
        findings.append(
            StaticFinding(
                rule_id="SEATA-NORM-002",
                severity="P0",
                category="asf_compliance",
                title="Invalid or missing `type:` in ```release-note block",
                message=(
                    f"Got `type: {rel_type or '<empty>'}`. Allowed values are: "
                    f"{', '.join(sorted(_ALLOWED_RELEASE_TYPES))} (or replace entire block with `NONE`)."
                ),
                tags=["ci-blocker", "changelog-policy"],
            )
        )
    if not fields.get("en"):
        findings.append(
            StaticFinding(
                rule_id="SEATA-NORM-002",
                severity="P0",
                category="asf_compliance",
                title="Missing English (`en:`) entry in ```release-note block",
                message="Bilingual release notes require a non-empty single-line `en:` summary.",
                tags=["ci-blocker", "changelog-policy"],
            )
        )
    if not fields.get("zh"):
        findings.append(
            StaticFinding(
                rule_id="SEATA-NORM-002",
                severity="P0",
                category="asf_compliance",
                title="Missing Chinese (`zh:`) entry in ```release-note block",
                message="Bilingual release notes require a non-empty single-line `zh:` summary.",
                tags=["ci-blocker", "changelog-policy"],
            )
        )
    return findings


def validate_wip_title(pr_title: str, labels: list[str] | None = None) -> list[StaticFinding]:
    """Enforce labeler.yml block-wip gate."""
    findings: list[StaticFinding] = []
    if _WIP_TITLE_RE.match(pr_title or ""):
        findings.append(
            StaticFinding(
                rule_id="SEATA-NORM-003",
                severity="P1",
                category="asf_compliance",
                title="WIP prefix in PR title blocks CI (`block-wip`)",
                message=f"PR title `{pr_title}` matches WIP pattern in `.github/workflows/labeler.yml`.",
                tags=["ci-blocker", "wip"],
            )
        )
    if labels and any(lbl.lower() == "do-not-merge/wip" for lbl in labels):
        findings.append(
            StaticFinding(
                rule_id="SEATA-NORM-003",
                severity="P1",
                category="asf_compliance",
                title="Label `do-not-merge/wip` blocks merge",
                message="PR carries `do-not-merge/wip` label enforced by `labeler.yml`.",
                tags=["ci-blocker", "wip"],
            )
        )
    return findings


def validate_asf_license_header(file_path: str, content: str) -> list[StaticFinding]:
    """Validate ASF Apache-2.0 license header (SlashAsterisk for .go) matching .licenserc.yaml."""
    norm = file_path.lstrip("./")
    if norm.endswith(("go.mod", "go.sum", ".json")) or norm in {"LICENSE", "NOTICE", "DISCLAIMER"}:
        return []
    if norm.startswith("licenses/"):
        return []
    if norm in _BSD_GO_ALLOWLIST:
        if "The Go Authors" not in content[:400]:
            return [
                StaticFinding(
                    rule_id="SEATA-NORM-004",
                    severity="P0",
                    category="asf_compliance",
                    title="Missing BSD-3-Clause Go Authors header",
                    message=f"`{norm}` is governed by `.licenserc-go-bsd.yaml` and must retain its Go Authors BSD header.",
                    file_path=norm,
                    line=1,
                )
            ]
        return []

    header_window = content[:1000]
    if norm.endswith(".go"):
        has_asf = "Licensed to the Apache Software Foundation" in header_window
        has_block_comment = header_window.lstrip().startswith("/*")
        if not has_asf or not has_block_comment:
            return [
                StaticFinding(
                    rule_id="SEATA-NORM-004",
                    severity="P0",
                    category="asf_compliance",
                    title="Missing or wrong-style ASF Apache-2.0 header on Go file",
                    message=(
                        f"`{norm}` must begin with a `/* ... */` (`SlashAsterisk`) ASF Apache-2.0 license header "
                        "per `.licenserc.yaml` (`skywalking-eyes`)."
                    ),
                    file_path=norm,
                    line=1,
                    tags=["ci-blocker", "license"],
                )
            ]
    return []


def scan_go120_and_seata_invariants(
    file_path: str,
    added_lines: list[tuple[int, str]],
) -> list[StaticFinding]:
    """Scan added Go lines for Go 1.20 breaks and high-precision Seata-Go anti-patterns."""
    norm = file_path.lstrip("./")
    if not norm.endswith(".go"):
        return []

    findings: list[StaticFinding] = []
    for line_no, text in added_lines:
        stripped = text.strip()
        if stripped.startswith("//"):
            continue

        # 1. Go 1.21+ stdlib import check
        imp_match = re.match(r'^(?:[A-Za-z_]\w*\s+)?"([^"]+)"$', stripped)
        if imp_match:
            pkg = imp_match.group(1)
            if pkg in _GO121_PLUS_STDLIB_IMPORTS:
                findings.append(
                    StaticFinding(
                        rule_id="SEATA-GO120-001",
                        severity="P0",
                        category="go120_compatibility",
                        title=f"Go 1.20 incompatibility: importing `{pkg}`",
                        message=_GO121_PLUS_STDLIB_IMPORTS[pkg],
                        file_path=norm,
                        line=line_no,
                        evidence=stripped,
                        tags=["go1.20", "ai-slop", "ci-blocker"],
                    )
                )
            if pkg == "github.com/agiledragon/gomonkey/v2":
                findings.append(
                    StaticFinding(
                        rule_id="SEATA-TEST-001",
                        severity="P1",
                        category="test_quality",
                        title="Avoid introducing new `gomonkey/v2` runtime patches",
                        message=(
                            "`gomonkey/v2` breaks on modern Go versions/ARM64/inlining and blocks multi-Go CI expansion. "
                            "Prefer interface injection, `gomock`, or `DATA-DOG/go-sqlmock`."
                        ),
                        file_path=norm,
                        line=line_no,
                        evidence=stripped,
                        tags=["gomonkey", "test-stability"],
                    )
                )

        # 2. Go 1.21+/1.22+ syntax/stdlib calls
        for pattern, msg in _GO121_PLUS_CALLS_RE:
            if pattern.search(stripped):
                findings.append(
                    StaticFinding(
                        rule_id="SEATA-GO120-002",
                        severity="P0",
                        category="go120_compatibility",
                        title="Go 1.21+/1.22+ API or syntax incompatible with Go 1.20",
                        message=msg,
                        file_path=norm,
                        line=line_no,
                        evidence=stripped,
                        tags=["go1.20", "ai-slop", "ci-blocker"],
                    )
                )

        # 3. Wrapping SeataError / SQLUndoDirtyError (or AT/undo rollback err) with fmt.Errorf("%w")
        is_at_undo_file = "at_resource_manager.go" in norm or "pkg/datasource/sql/undo/" in norm
        if "fmt.Errorf" in stripped and "%w" in stripped and (
            "SQLUndoDirtyError" in stripped
            or "SeataError" in stripped
            or "serr." in stripped
            or is_at_undo_file
        ):
            findings.append(
                StaticFinding(
                    rule_id="SEATA-TX-010",
                    severity="P0",
                    category="distributed_tx_invariant",
                    title="Wrapping `*serr.SeataError` / `SQLUndoDirtyError` with `%w` can break bare type assertions",
                    message=(
                        "`BaseUndoLogManager.Undo` and `ATSourceManager.BranchRollback` use bare `err.(*serr.SeataError)` "
                        "type assertions. Wrapping a SeataError with `fmt.Errorf(\"...: %w\", err)` causes dirty-write "
                        "errors to lose `BranchStatusPhasetwoRollbackFailedUnretryable`, triggering infinite TC rollback retries "
                        "or returning Phase-1 status codes. Migrate callers to `errors.As(err, &seataErr)` or return unwrapped."
                    ),
                    file_path=norm,
                    line=line_no,
                    evidence=stripped,
                    tags=["invariant-10", "at-undo", "dirty-write"],
                )
            )

        # 4. Bare type assertion on *serr.SeataError instead of errors.As
        if ".(*serr.SeataError)" in stripped or ".(*errors.SeataError)" in stripped:
            findings.append(
                StaticFinding(
                    rule_id="SEATA-TX-010B",
                    severity="P1",
                    category="distributed_tx_invariant",
                    title="Bare `*serr.SeataError` type assertion instead of `errors.As`",
                    message=(
                        "Use `var seataErr *serr.SeataError; errors.As(err, &seataErr)` so wrapped errors preserve "
                        "retryable vs unretryable Phase-2 branch classification."
                    ),
                    file_path=norm,
                    line=line_no,
                    evidence=stripped,
                    tags=["invariant-10", "error-handling"],
                )
            )

        # 5. gRPC outgoing metadata wipeout (production code only — tests construct fixture contexts)
        if (
            not norm.endswith("_test.go")
            and "metadata.NewOutgoingContext(" in stripped
            and "pkg/integration/grpc" in norm
        ):
            findings.append(
                StaticFinding(
                    rule_id="SEATA-TX-004",
                    severity="P1",
                    category="distributed_tx_invariant",
                    title="`metadata.NewOutgoingContext` overwrites existing gRPC headers",
                    message=(
                        "Calling `metadata.NewOutgoingContext` wipes caller auth tokens and trace headers. "
                        "Use `metadata.AppendToOutgoingContext(ctx, constant.XidKey, xid)` instead."
                    ),
                    file_path=norm,
                    line=line_no,
                    evidence=stripped,
                    tags=["invariant-4", "grpc", "xid-propagation"],
                )
            )

        # 6. Unsynchronized double-checked locking with sync.Once
        if re.search(r"if\s+\w+\s*==\s*nil\s*\{", stripped) and "once.Do" in stripped:
            findings.append(
                StaticFinding(
                    rule_id="SEATA-TX-013",
                    severity="P1",
                    category="concurrency",
                    title="Unsynchronized double-checked locking around `sync.Once`",
                    message=(
                        "Reading a non-atomic singleton pointer before `once.Do` is a Go memory-model data race under `-race`. "
                        "Call `once.Do(...)` unconditionally without the outer `if instance == nil` guard."
                    ),
                    file_path=norm,
                    line=line_no,
                    evidence=stripped,
                    tags=["invariant-13", "data-race"],
                )
            )

        # 7. Non-context database/sql calls inside Seata-managed packages
        if (
            not norm.endswith("_test.go")
            and re.search(r"\.(Exec|Query|QueryRow|Begin)\s*\(", stripped)
            and "Context(" not in stripped
            and ("pkg/datasource/sql" in norm or "pkg/rm/tcc" in norm)
        ):
                findings.append(
                    StaticFinding(
                        rule_id="SEATA-TX-004B",
                        severity="P1",
                        category="distributed_tx_invariant",
                        title="Non-Context `database/sql` call risks escaping Global Transaction XID",
                        message=(
                            "Calling `.Exec`/`.Query`/`.Begin` without `Context` passes `context.Background()`, "
                            "making `tm.IsGlobalTx(ctx)` false and silently executing SQL outside AT/XA global transactions."
                        ),
                        file_path=norm,
                        line=line_no,
                        evidence=stripped,
                        tags=["invariant-4", "xid-propagation"],
                    )
                )

    return findings
