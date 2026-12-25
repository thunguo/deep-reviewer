---
name: generic-repo-review
description: Auto-discover repository conventions, CI gates, test runners, and AI-era code smells for any GitHub repository.
license: Apache-2.0
metadata:
  path_triggers:
    - "*"
---

# Generic Repository Review Skill

## Workflow
1. Inspect repository governance files first: `README.md`, `CONTRIBUTING.md`, `AGENTS.md`, `.github/workflows/*`, and linter/formatter configs.
2. Run available build, lint, and targeted test commands inside `/workspace` against the merged base+PR tree.
3. Audit changed code paths beyond the diff hunk: trace callers, error propagation, concurrency/resource leaks, boundary inputs, and security regressions.
4. Reject speculative comments: every reported P0/P1 defect must cite exact `file:line` and concrete reproduction reasoning or command output.
