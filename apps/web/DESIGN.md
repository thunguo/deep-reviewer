# DeepReviewer — Production AI-Native Product UI/UX Architecture

## 1. Benchmark & Component Ecosystem Synthesis

DeepReviewer combines the interaction architecture of modern AI software engineering platforms (**CodeRabbit Review**, **Greptile Code Tour**, **Cursor Cloud Agents**, **Devin 2.0**, **Linear**) with production components directly integrated from five specialized UI ecosystems:

1. **Beautiful UI (`beautifului.dev`) — AI-Native Agent Primitives**:
   - `MatrixLoader` (`LoaderGrid`): 3×3 / 4×4 pixel-pulse grid + shimmer status label + live elapsed timer.
   - `AgentThinkingTrace` (`ThinkingState` + `ToolChips`): Collapsible multi-agent Chain-of-Thought timeline with animated vertical spine, sub-agent badges, `SKILL.md` pills, and sandbox terminal drawer.
   - `VerdictRecommendationCard` (`RecommendationCard`): Structured AI merge verdict card with signal strength meter and human-in-the-loop guidance.
   - `FloatingSelectionDock` (`SelectionActions`): Spring-animated bottom floating action bar for selective GitHub review comment publishing (`COMMENT` / `REQUEST_CHANGES`).
   - `AgentPromptBar` (`PromptBar`): Interactive follow-up copilot bar with quick diagnostic chips and instant workspace wake/re-review triggers.
2. **Aceternity UI (`ui.aceternity.com/registry`)**:
   - `GlowingEffect`: Proximity pointer-tracking conic-gradient border illumination on hero & Bento cards.
   - `Spotlight`: Dual volumetric light beams on the unauthenticated product showcase.
   - `BentoGrid` & `Compare`: Modular Bento layout and interactive before/after patch comparison.
3. **React Bits (`reactbits.dev/r`)**:
   - `SpotlightCard`: Physics-smoothed cursor spotlight with edge flare and dark/light palettes.
   - `CountUp`: Slot-rolling odometer numerals (`mode="roll"`) for metrics, scores, and telemetry.
   - `ShinyText` & `BlurText`: Gamma-blended metallic text sheen and staggered blur-focus headline reveals.
4. **Transitions.dev (`transitions.dev`)**:
   - Motion token grammar (`cubic-bezier(0.22, 1, 0.36, 1)`), `MorphCopyButton` (blur-scale copy → check icon morph), gliding sidebar/tab highlights, and grid-row `1fr / 0fr` accordions.
5. **21st.dev & shadcn/ui (`radix-ui`, `cmdk`, `sonner`, `react-markdown`)**:
   - Inset-sheet workspace shell (`AppSidebar` + rounded elevated main viewport), `cmdk` `⌘K` Command Palette, Radix `Dialog` / `Popover` / `DropdownMenu` / `Tooltip` / `Checkbox`, `sonner` toasts, and full GFM Markdown + inline-code rendering (`RichMarkdown`).

---

## 2. Information Architecture & Spatial Layout

### A. Flagship Showcase & Sign-In (`LoginScreen`)
- Full-bleed dark/light showcase with Aceternity `Spotlight`, ReactBits `BlurText` hero, rolling `CountUp` trust metrics, 1-click GitHub OAuth & Seata-Go PR #1299 live demo launch, an interactive live **DeepAgents Harness Preview Window** (wrapped in Aceternity `GlowingEffect`), and a 4-card architectural Bento Grid.

### B. Inset-Sheet AI Workspace Shell (`AppSidebar` + Main Sheet)
- **Left Collapsible Workspace Sidebar (`248px` / `60px`)**:
  - Workspace brand header, `⌘K` search bar, `+ 发起 PR 审查` button.
  - 6 dedicated workspaces with gliding active indicator & live badges:
    1. **指挥中心 (`overview`)** — Bento KPI telemetry (`CountUp`), active PR triage cards, 48h sandbox pulse, and quick-start workflows.
    2. **PR 深度审查台 (`studio`)** — CodeRabbit/Greptile-style multi-lens PR IDE:
       - Lens 1: **AI 审查综述 (`walkthrough`)** — Verdict Recommendation Card, 6-Dimension Bento Scorecard, Interactive 6-Stage Zero-Trust Verification Pipeline, Rich Markdown Executive Summary, and Prioritized Findings Feed.
       - Lens 2: **代码变更与批注 (`diff`)** — Collapsible File Tree Navigator + harmonized Split/Unified `@git-diff-view/react` viewer + rich Markdown anchored finding cards + Suggested Fix blocks + Floating Batch Publish Dock.
       - Lens 3: **冲突补丁与 CI (`patch-ci`)** — `git apply` patch viewer, Aceternity `Compare` conflict view, sandbox verification log, and GitHub Check Runs matrix.
       - Right Collapsible **DeepAgents Co-Pilot & Trace Studio** (`AgentThinkingTrace`, `RubricMiddleware` 4/4 Quality Gate, and bottom `AgentPromptBar`).
    3. **冲突实验室 (`conflicts`)** — Global cross-PR conflict resolution & `git apply` publishing center.
    4. **每日自动巡检 (`patrol`)** — DBOS Cron open-PR risk matrix with 1-click deep review dispatch.
    5. **48h 沙箱工作区 (`sandboxes`)** — Visual Docker Isolated-Pod lifecycle pool with TTL progress rings, 0-CPU suspend telemetry, Wake/Suspend/Destroy, and expired reaper.
    6. **专家套件与网关 (`settings`)** — Interactive Skill Pack Inspector (`seata-go` 8 skills & 5 E2E topologies + `generic`), Repo Onboarding, `sub2api` native multi-protocol router, and 4-Layer Zero-Trust Security Audit panel.
  - Recent PR Quick-Switch list + Zero-Trust `NoMergeGuard` shield footer + User/Quota/Theme menu.
