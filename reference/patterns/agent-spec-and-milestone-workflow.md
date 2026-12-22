---
title: "Agent-Driven Game Spec, Bootstrap Proof, and Milestone Workflow"
scope: "engine-agnostic"
status: "verified"
last_verified: "2026-12-21"
tags: ["workflow", "agents", "specs", "milestones", "scoping"]
sources: ["top_dog", "Caravaner", "JobTower", "Daedalus", "Argus", "city_swap"]
---

# Agent-Driven Game Spec, Bootstrap Proof, and Milestone Workflow

## When to Use
Use when starting any multi-session agent-built game or interactive tool so fresh agent sessions stay aligned, avoid over-engineering, and prove the build/test loop before writing gameplay code.

## Core Design

### 1. Authority-Ordered Numbered Docs (`dev_docs/`)
Keep a small, explicit precedence hierarchy so conflicts resolve automatically without guessing:
- **Small prototypes / tools (Daedalus 5-doc packet):**
  `00_PHILOSOPHY` > `01_PROJECT_BRIEF` > `02_INTERACTION_SPEC` > `03_IMPLEMENTATION_SPEC` > `04_AI_BUILD_PACKET`
  Include **Minimum Lovable Prototype (MLP)** stopping criteria, an explicit **Out of Scope** list, and **Common Failure Modes** (e.g., *"Do not build a general-purpose node editor"*).
- **Full games (`top_dog` / `Caravaner` / `JobTower`):**
  Numbered domain specs (`00_OVERVIEW`..`08_VALIDATION`), a living task tracker (`09_TASKS.md`), a decision log (`10_DECISIONS.md`), and a 1-page root `AGENTS.md` pointing to the exact build, test, and smoke-test commands.

### 2. Confirmed vs. Reversible Decisions (`10_DECISIONS.md`)
Separate decisions into two explicit buckets (from `JobTower`):
- **Confirmed (`D01`..`Dnn`):** Owner-approved design or technical rulings. Agents must not alter these without asking.
- **Reversible Baselines (`B01`..`Bnn`):** Pragmatic defaults chosen during implementation so agents don't stall on minor choices, clearly flagged for easy revision.

### 3. Bootstrap Proof First (`TD-001` Pattern)
Before implementing any gameplay systems, run a single **Bootstrap Proof** task (`top_dog/dev_docs/12_TD_001_BOOTSTRAP_ASSIGNMENT.md`):
1. Scaffold solution (`Core`, `Godot`, `Tests`), wire `studio-sim-core` + `studio-devtools`.
2. Add one trivial deterministic `ProofService` + one tuning parameter + reflection `ArchitectureBoundaryTests`.
3. Add `MainProof.tscn`, `smoke_test.gd`, and `tools/verify.ps1`.
4. Verify the entire pipeline passes green before touching gameplay.

### 4. Phase-Gated Handoffs & Session Continuity (`Argus` Pattern)
- **Phase 0 Contracts:** Define pure types/interfaces with zero runtime logic before building subsystems.
- **Short Session Handoff (`NEWSESSIONPROMPT.md`):** Keep a 10-line prompt telling any fresh agent session which milestone/phase is active, which files are authoritative, and which verification command defines "done."
- **End-of-Milestone Harvest:** Run `harvest-learnings` at the close of each milestone to feed new engine gotchas and reusable patterns back into `game-studio-kit/inbox/`.

## Pitfalls
- **Never edit tests to hide defects** (explicit rule in `JobTower/AGENTS.md`): fix the implementation or escalate a spec conflict.
- **Avoid giant unindexed game bibles as primary agent prompts:** distill active vertical-slice contracts into numbered specs so agents don't implement deferred features prematurely.
