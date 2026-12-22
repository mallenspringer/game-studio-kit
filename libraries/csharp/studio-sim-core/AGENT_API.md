---
library: "studio-sim-core"
engine: "csharp-net8"
engine_version: "net8.0 (engine-agnostic, Godot 4.7+ compatible)"
version: "0.1.0"
last_verified: "2026-12-21"
---

# Studio.SimCore — Agent Integration Guide

## Purpose
Pure `.NET 8` deterministic simulation primitives shared across all C# / Godot games: named-stream `Pcg32` RNG, 64-bit FNV-1a `StateHashBuilder`, `FixedPoint100` / `BasisPoints`, `StableId`, multi-clock `ClockCoordinator`, bounds-validated `TuningRegistry`, and crash-safe `VersionedSaveStore<T>`. Has **zero** Godot or third-party dependencies.

## Installation / Sync
Reference `Studio.SimCore.csproj` directly from your pure C# Core project (or copy `src/Studio.SimCore/` into your game repo):
```xml
<ItemGroup>
  <ProjectReference Include="..\..\game-studio-kit\libraries\csharp\studio-sim-core\src\Studio.SimCore\Studio.SimCore.csproj" />
</ItemGroup>
```

## Public API
- **RNG (`Studio.SimCore.Random`):**
  - `RngStreamSet(ulong masterSeed)` → `GetStream(string name)` returns an isolated `Pcg32`; `ExportStates()` / `RestoreStates(...)` for deterministic saves.
  - `Pcg32`: `NextUInt32()`, `NextInt(max)`, `NextInt(min, max)`, `NextLong(max)`, `NextDouble()`, `RollBasisPoints(bps)`, `RollChance(0..1)`, `PickWeightedIndex(weights)`, `DrawWeightedWithoutReplacement(...)`, `Shuffle(list)`.
- **Determinism (`Studio.SimCore.Determinism`):**
  - `StateHashBuilder`: `MixBool`, `MixInt32`, `MixInt64`, `MixUInt64`, `MixDouble(val, places)`, `MixString`, `MixStableId`, `MixRngStreams`, `.Value`.
  - `BasisPoints` (`10000 = 100%`), `FixedPoint100` (`Scale = 100`, `DivideRoundHalfUp`, `FromDouble`, `ToIntRoundHalfUp`, `Format`), `StableId` (ordinal `IComparable`).
- **Time (`Studio.SimCore.Time`):**
  - `ClockCoordinator(double fixedTickHz = 60.0)`: `SetMode(ClockMode.Running | TacticalFreeze | Paused)`, `Advance(dt)` returns fixed simulation tick count while keeping `PresentationTimeSeconds` alive.
- **Tuning (`Studio.SimCore.Tuning`):**
  - `TuningRegistry` + `TuningParameter<T>(key, label, desc, default, min, max, TuningApplyBoundary, domain, units)` with `StageValue`, `ApplyBoundary`, `ExportPreset`, atomic `ImportPreset`.
- **Persistence (`Studio.SimCore.Persistence`):**
  - `VersionedSaveStore<T>(path, currentSchemaVersion, storage?, migrations?, validator?)` → `SaveAtomic(payload)`, `Load()` (`Loaded`, `NotFound`, `MainCorruptBackupAvailable`, `UnsupportedVersion`, `BothCorrupt`, `InvalidData`), `LoadBackup()`.
  - `FileAtomicStorage` (with `OnBeforeAtomicCommit` crash-test hook), `InMemoryAtomicStorage`, `JsonMigrationPipeline` + `IJsonSchemaMigrator`.

## Minimal Wiring Example
```csharp
using Studio.SimCore.Random;
using Studio.SimCore.Determinism;
using Studio.SimCore.Time;
using Studio.SimCore.Persistence;

var rng = new RngStreamSet(1337);
int roll = rng.GetStream("combat").NextInt(1, 21);

var clock = new ClockCoordinator(60.0);
clock.SetMode(ClockMode.TacticalFreeze); // SimulationTick pauses; UI/minigames keep running
int simTicks = clock.Advance(0.016);     // 0

var store = new VersionedSaveStore<MySave>("saves/slot1.json", currentSchemaVersion: 1);
store.SaveAtomic(mySave);
var loaded = store.Load();
```

## Invariants & Gotchas
- `VersionedSaveStore<T>` expects a numeric schema version property (`SchemaVersion`, `schemaVersion`, or `schema_version`) on the serialized root JSON object.
- Never pass `System.Random` into simulation code; always derive named streams from `RngStreamSet` so advancing loot/UI rolls never perturbs AI or map generation.
- `TuningRegistry.ImportPreset` validates **all** keys and bounds before mutating any parameter (all-or-nothing).

## Smoke Test
```powershell
dotnet test "C:\Users\Michael\Documents\00 - apps\game-studio-kit\libraries\csharp\studio-sim-core\tests\Studio.SimCore.Tests\Studio.SimCore.Tests.csproj" -p:NuGetAudit=false
```
