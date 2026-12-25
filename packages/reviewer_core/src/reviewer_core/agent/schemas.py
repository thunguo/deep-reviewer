"""Structured Pydantic schemas for DeepAgents Review outputs and 6-dimension Merge Readiness Verdicts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

VerdictLiteral = Literal[
    "READY_TO_MERGE",
    "READY_WITH_MINOR_NITS",
    "NEEDS_AUTHOR_CHANGES",
    "CONFLICT_OR_CI_BLOCKED",
    "ARCHITECTURE_HIGH_RISK",
]


class FindingItem(BaseModel):
    rule_id: str = "AGENT-REVIEW"
    severity: Literal["P0", "P1", "P2", "INFO"] = "P1"
    category: str = "correctness"
    title: str
    body_markdown: str
    file_path: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    side: Literal["RIGHT", "LEFT"] = "RIGHT"
    suggested_code: str | None = None
    evidence: str | None = None
    source_agent: str = "chief_reviewer"


class SixDimensionScorecard(BaseModel):
    distributed_tx_safety: int = Field(ge=0, le=100, default=100)
    concurrency_and_lang_compat: int = Field(ge=0, le=100, default=100)
    norms_and_compliance: int = Field(ge=0, le=100, default=100)
    test_and_e2e_coverage: int = Field(ge=0, le=100, default=100)
    ci_health: int = Field(ge=0, le=100, default=100)
    merge_conflict_readiness: int = Field(ge=0, le=100, default=100)


class ReviewReportOutput(BaseModel):
    merge_verdict: VerdictLiteral
    summary_markdown: str
    scorecard: SixDimensionScorecard
    findings: list[FindingItem] = Field(default_factory=list)
    e2e_tests_executed: list[str] = Field(default_factory=list)
    e2e_summary: str = ""
