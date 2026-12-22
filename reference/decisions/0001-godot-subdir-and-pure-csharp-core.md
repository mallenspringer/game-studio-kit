---
id: "ADR-0001"
title: "Standardize Godot C# Games on Isolated godot/ Subdir and Pure .NET 8 Core"
status: "accepted"
date: "2026-12-21"
scope: "godot-4.7-csharp"
---

# ADR-0001: Standardize Godot C# Games on Isolated `godot/` Subdir and Pure `.NET 8` Core

## Context
Across five Godot 4.7.2 C# projects (`Caravaner`, `city_swap`, `hex-map`, `JobTower`, `top_dog`), we tested two layouts:
1. Root-level `project.godot` (`Caravaner`, `city_swap`), which required scattering `.gdignore` files across `src/`, `tests/`, `scripts/`, and `dev_docs/` plus custom `<DefaultItemExcludes>` or `<EnableDefaultCompileItems>false</EnableDefaultCompileItems>` overrides in the Godot `.csproj`.
2. Subdirectory-isolated `godot/` (`top_dog`, `JobTower`), where `project.godot` and `<Game>.Godot.csproj` live cleanly inside `godot/` while pure `.NET 8` simulation (`src/<Game>.Core/`) and `xUnit` tests (`tests/<Game>.Tests/`) live at the repository root.

We also hit recurring Windows automation failures whenever scripts launched `Godot.exe` instead of `Godot_console.exe`.

## Decision
All new Godot C# game projects in the studio will:
1. Place `project.godot` and `<Game>.Godot.csproj` inside a dedicated `godot/` subdirectory (never repo root).
2. Keep authoritative simulation, RNG, persistence, and content validation inside pure `.NET 8` class libraries under `src/` with zero `GodotSharp` references, enforced by a reflection unit test.
3. Ship a one-command `tools/verify.ps1` running `dotnet build -p:NuGetAudit=false`, `dotnet test --no-build`, and a `Godot_console.exe --headless --path godot -s res://tests/smoke_test.gd` runtime verification check.
4. Import shared studio libraries (`studio-sim-core`, `studio-devtools`, `studio-input-ui`) instead of re-implementing RNG, atomic saves, dev consoles, or focus/controller helpers per game.

## Consequences
- **Upsides:** Clean `.csproj` files, zero `.gdignore` boilerplate, sub-second `dotnet test` loops for agents, reliable Windows CI/headless smoke tests, and direct reuse of shared studio C# packages.
- **Trade-offs / When to deviate:** Tiny 1–2 day visual experiments (`hex-map` single-project study) or pure shader toys with minimal simulation logic may stay single-project to avoid solution overhead.
