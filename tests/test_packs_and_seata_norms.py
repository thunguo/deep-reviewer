"""Tests for PackRegistry, packs/seata-go (8 skills, 5 E2E profiles, rubric), Seata-Go norms, and Go AST parser."""

from __future__ import annotations

from pathlib import Path

from reviewer_core.github_gateway import find_enclosing_go_symbols, parse_unified_diff

from pack_sdk import (
    PackRegistry,
    scan_go120_and_seata_invariants,
    validate_asf_license_header,
    validate_changes_freeze,
    validate_release_note_block,
    validate_wip_title,
)

PACKS_DIR = Path("/Users/macbook/seata-go-reviewer/packs")


def test_pack_registry_loads_seata_go_and_generic_packs() -> None:
    registry = PackRegistry(PACKS_DIR)
    seata = registry.resolve_for_repo("apache/incubator-seata-go")
    assert seata.pack_id == "seata-go"
    assert len(seata.skills) == 8
    assert len(seata.sidecar_profiles) == 5
    assert set(seata.sidecar_profiles.keys()) == {
        "seata-at-mysql",
        "seata-at-postgres",
        "seata-xa-dual-mysql",
        "seata-tcc-fence",
        "seata-saga-e2e",
    }
    assert "Rubric" in seata.rubric_text or "READY_TO_MERGE" in seata.rubric_text

    # Fork of incubator-seata-go also resolves to seata-go
    assert registry.resolve_for_repo("myuser/incubator-seata-go").pack_id == "seata-go"
    # Arbitrary repo falls back to generic
    generic = registry.resolve_for_repo("acme/some-rust-service")
    assert generic.pack_id == "generic"
    assert len(generic.skills) >= 1


def test_seata_changelog_and_wip_policy_validators() -> None:
    assert len(validate_changes_freeze(["changes/dev.md", "pkg/tm/context.go"])) == 1
    assert len(validate_changes_freeze(["pkg/tm/context.go"])) == 0

    assert validate_release_note_block("```release-note\nNONE\n```") == []
    assert (
        validate_release_note_block(
            "```release-note\ntype: bugfix\nen: fix AT rollback error assertion\nzh: 修复 AT 回滚错误断言\n```"
        )
        == []
    )
    assert len(validate_release_note_block("No release note here")) == 1
    assert len(validate_release_note_block("```release-note\ntype: invalid\nen: a\n```")) >= 2

    assert len(validate_wip_title("[WIP] refactor(sql): test")) == 1
    assert len(validate_wip_title("fix(sql): ok", labels=["do-not-merge/wip"])) == 1
    assert validate_wip_title("fix(sql): clean title", labels=["bug"]) == []


def test_asf_license_headers_and_go_bsd_allowlist() -> None:
    good_go = "/*\n * Licensed to the Apache Software Foundation (ASF)\n */\npackage sql\n"
    assert validate_asf_license_header("pkg/tm/new_file.go", good_go) == []
    bad_go = "// Licensed to the Apache Software Foundation\npackage sql\n"
    assert len(validate_asf_license_header("pkg/tm/new_file.go", bad_go)) == 1  # must be /* ... */
    bsd_go = "// Copyright 2016 The Go Authors. All rights reserved.\npackage util\n"
    assert validate_asf_license_header("pkg/datasource/sql/util/sql.go", bsd_go) == []


def test_go120_and_seata_static_invariant_scanners() -> None:
    added = [
        (10, '\t"slices"'),
        (11, '\t"github.com/agiledragon/gomonkey/v2"'),
        (25, "\tfor i := range 10 {"),
        (40, '\twrapped := fmt.Errorf("undo failed: %w", SQLUndoDirtyError)'),
        (41, "\ttransErr, ok := wrapped.(*serr.SeataError)"),
        (52, "\tctx = metadata.NewOutgoingContext(ctx, metadata.New(header))"),
        (60, "\tif instance == nil { once.Do(func() { instance = &x{} }) }"),
        (72, "\t_, _ = db.Exec(query)"),
    ]
    findings = scan_go120_and_seata_invariants("pkg/integration/grpc/at_resource_manager.go", added)
    rule_ids = {f.rule_id for f in findings}
    assert "SEATA-GO120-001" in rule_ids
    assert "SEATA-GO120-002" in rule_ids
    assert "SEATA-TEST-001" in rule_ids
    assert "SEATA-TX-010" in rule_ids
    assert "SEATA-TX-010B" in rule_ids
    assert "SEATA-TX-004" in rule_ids
    assert "SEATA-TX-013" in rule_ids

    sql_findings = scan_go120_and_seata_invariants("pkg/datasource/sql/conn_at.go", [(72, "\t_, _ = db.Exec(query)")])
    assert any(f.rule_id == "SEATA-TX-004B" for f in sql_findings)


def test_unidiff_and_tree_sitter_go_symbol_extraction() -> None:
    sample_go = """package sql

type ATSourceManager struct{}

func (a *ATSourceManager) BranchRollback(xid string) error {
\treturn nil
}
"""
    syms = find_enclosing_go_symbols(sample_go, [6])
    assert len(syms) == 1
    assert syms[0].kind == "method"
    assert syms[0].name == "BranchRollback"

    diff = """diff --git a/pkg/tm/demo.go b/pkg/tm/demo.go
--- a/pkg/tm/demo.go
+++ b/pkg/tm/demo.go
@@ -1,1 +1,2 @@
 package tm
+// added comment
"""
    parsed = parse_unified_diff(diff)
    assert len(parsed) == 1
    assert parsed[0].path == "pkg/tm/demo.go"
    assert parsed[0].added_lines == [(2, "// added comment")]
