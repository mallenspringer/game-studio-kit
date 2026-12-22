# Game Studio Kit — Master Catalog

> **For Agents:** Read this file first before building a reusable game subsystem from scratch or debugging an unfamiliar engine quirk. Keep entries to one crisp line so this index stays fast to scan.

---

## Reusable Libraries (`libraries/`)

| Library | Engine / Version | Path | Summary |
| :--- | :--- | :--- | :--- |
| `studio-sim-core` | C# `.NET 8` (engine-agnostic) | `libraries/csharp/studio-sim-core/AGENT_API.md` | Named-stream `Pcg32` RNG, FNV-1a `StateHashBuilder`, `FixedPoint100`/`BasisPoints`, `StableId`, `ClockCoordinator`, `TuningRegistry`, and crash-safe `VersionedSaveStore<T>`. |
| `studio-devtools` | Godot `4.7.2 .NET` | `libraries/godot/studio-devtools/AGENT_API.md` | Drop-in `F10` drawer & `` ` `` console: `OS.AddLogger` redacted ring buffer, "Export / Copy for LLM" report, live `TuningRegistry` & `ShaderMaterial` editors, playtest notes. |
| `studio-input-ui` | Godot `4.7.2 .NET` + pure `.NET 8` | `libraries/godot/studio-input-ui/AGENT_API.md` | `CardinalStickProcessor` (bowtie/hysteresis/snapback/DAS), Xbox/PS/Nintendo/SteamDeck glyphs & rebind settings, `QueueFree`-safe `UiFocusHelper`, `ModalInputGuard`. |

---

## Engine Gotchas & Quirks (`reference/engines/`)

| Topic | Engine / Version | Path | Summary |
| :--- | :--- | :--- | :--- |
| Build, Layout & Headless Verification | Godot `4.7.2 .NET` | `reference/engines/godot/4.7-csharp-build-and-verification.md` | `Godot_console.exe` on Windows, `godot/` subdir isolation, offline `-p:NuGetAudit=false`, `--import`, `smoke_test.gd` JSON bridge, `FramePostDraw` capture. |
| Rendering, Procedural Meshes & Shaders | Godot `4.7.2 .NET` | `reference/engines/godot/4.7-rendering-and-shaders.md` | GL Compatibility `GlowEnabled`→`BGMode.Sky`, `ArrayMesh` `Custom0` shift flags, CW winding + linear vertex colors, `NextPass` data washes, 2D overlay above bokeh DOF, integer pixel scaling. |
| UI Focus, Modals, Time & Controllers | Godot `4.7.2 .NET` | `reference/engines/godot/4.7-ui-focus-and-input.md` | `QueueFree` focus guards, same-frame modal input bleed, suspending gameplay keys in dev drawers, avoiding `Engine.TimeScale = 0`, analog stick grid pitfalls. |

---

## Game Architecture Patterns (`reference/patterns/`)

| Pattern | Scope | Path | Summary |
| :--- | :--- | :--- | :--- |
| Godot C# Clean Architecture | Godot `4.7` C# | `reference/patterns/godot-csharp-clean-architecture.md` | Pure `.NET 8` Core + reflection boundary test + `godot/` subdir + 5-stage `verify.ps1` + headless bot calibration runner. |
| Agent Spec & Milestone Workflow | Engine-agnostic | `reference/patterns/agent-spec-and-milestone-workflow.md` | Numbered authority docs, `TD-001` Bootstrap Proof, Confirmed (`D##`) vs Reversible (`B##`) decisions, MLP guardrails, `NEWSESSIONPROMPT.md`. |
| Real-Time Web Rendering & Media Gotchas | Web / TypeScript | `reference/patterns/web-realtime-rendering-gotchas.md` | PixiJS v8, React/Zustand 60fps hot-path bypass, WebGPU buffer pooling, WebCodecs `frame.close()`/backpressure, Canvas `GlowSpriteCache`, WebAudio look-ahead, Playwright SwiftShader. |
| 2D Editor Command, Undo & Recovery | Engine-agnostic | `reference/patterns/2d-editor-command-and-undo.md` | Unidirectional `Tool -> Command -> Validator -> Model -> Renderer`, validator rollback, byte-budgeted undo + SHA-256 blob GC, generational crash recovery. |

---

## Studio Decisions / ADRs (`reference/decisions/`)

| Decision | Status | Path | Summary |
| :--- | :--- | :--- | :--- |
| ADR-0001: Isolated `godot/` Subdir & Pure `.NET 8` Core | Accepted | `reference/decisions/0001-godot-subdir-and-pure-csharp-core.md` | Standardize new Godot C# games on `godot/` subdir layout, pure `.NET 8` simulation core, `Godot_console.exe` verification, and shared studio libraries. |

---

## Active Studio Skills (`plugins/game-studio-kit/skills/`)

| Skill | Purpose |
| :--- | :--- |
| `studio-consult` | Look up existing libraries, gotchas, and patterns before building or debugging. |
| `harvest-learnings` | Extract structured learning cards from a game project into `inbox/`. |
| `curate-studio-kit` | Triage `inbox/`, promote verified entries into `reference/`, and refresh this catalog. |
