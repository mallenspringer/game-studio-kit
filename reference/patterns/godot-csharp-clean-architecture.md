---
title: "Godot 4.7 C# Clean Architecture & Headless Verification Pattern"
scope: "godot-4.7-csharp"
status: "verified"
last_verified: "2026-12-21"
tags: ["architecture", "godot", "csharp", "testing", "determinism"]
sources: ["top_dog", "Caravaner", "city_swap", "JobTower", "hex-map"]
---

# Godot 4.7 C# Clean Architecture & Headless Verification Pattern

## When to Use
Use for any strategy, RPG, simulation, roguelite, or management game in Godot C# where reliability, deterministic replay, balance calibration, and fast agent-driven test loops matter. (Overkill for tiny 1-day jam prototypes with zero simulation logic.)

## Core Design

### 1. Directory & Solution Layout
```text
<GameName>/
├── <GameName>.sln
├── src/
│   ├── <GameName>.Core/          # Pure .NET 8 simulation (ZERO GodotSharp refs)
│   └── <GameName>.Content/       # Optional JSON/CSV content loader & validator
├── godot/
│   ├── project.godot             # Isolated from src/ and tests/
│   ├── <GameName>.Godot.csproj   # References Core + studio libraries
│   ├── scenes/
│   ├── scripts/                  # Thin presentation adapters only
│   └── tests/smoke_test.gd       # Headless SceneTree verification bridge
├── tests/
│   └── <GameName>.Tests/         # xUnit 2.9+ headless unit, replay & boundary tests
└── tools/
    └── verify.ps1                # One-command build + dotnet test + Godot smoke test
```

### 2. Core/Engine Isolation Rules
- **Authoritative Core (`src/<GameName>.Core`):** Pure C# `.NET 8`, `<Nullable>enable</Nullable>`, zero `Godot` references. Enforce with a reflection unit test (`ArchitectureBoundaryTests`) that asserts no referenced assembly starts with `Godot`.
- **Command → Snapshot Flow:** Godot translates user input into typed commands; Core validates, mutates deterministically, and returns immutable snapshots or domain events. Never let duplicate physics callbacks or button bounce double-spend resources—deduplicate by `CommandId`.
- **Determinism Invariants:**
  - Never use `System.Random`, `DateTime.Now`, or `Guid.NewGuid()` inside Core. Use named streams from `libraries/csharp/studio-sim-core/` (`RngStreamSet`).
  - Never depend on `Dictionary<K,V>` iteration order or `GetHashCode()` for tie-breaks; use `SortedDictionary` / `StringComparer.Ordinal` and explicit ID ordering.
  - Use integer fixed-point (`FixedPoint` / `BasisPoints`) for fractional economy/spillover mechanics.

### 3. Five-Stage `tools/verify.ps1` Gate
1. Confirm `dotnet` SDK and `Godot_console.exe` are available.
2. `dotnet restore` & `dotnet build <GameName>.sln -p:NuGetAudit=false`.
3. `dotnet test --no-build` (unit, determinism, save-crash, and reflection boundary tests).
4. `Godot_console.exe --headless --path godot --import` (when assets changed).
5. `Godot_console.exe --headless --path godot -s res://tests/smoke_test.gd` (instantiates proof/main scenes, invokes C# verification returning `{"success": true}`).

### 4. Headless Balance Calibration (No Silent Rebalancing)
For strategy/RPG games (`city_swap`, `JobTower`), add a small CLI runner that runs 100–200 seeded bot games in parallel (`Parallel.ForEach`), checks per-turn invariants and strategy separation, and writes a human-reviewable Markdown calibration report instead of letting agents silently tweak balance constants.

## Pitfalls
- Don't put `project.godot` at the repo root—it forces `.gdignore` files everywhere and `.csproj` item exclusions.
- Don't skip the Godot headless smoke test: `dotnet test` alone misses broken `.tscn` paths, missing resources, and C# script binding errors.
