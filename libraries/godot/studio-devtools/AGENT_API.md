---
library: "studio-devtools"
engine: "godot"
engine_version: "4.7.2 .NET (net8.0)"
version: "0.1.0"
last_verified: "2026-12-21"
---

# Studio.Godot.DevTools — Agent Integration Guide

## Purpose
Drop-in Godot 4.7 C# developer overlay combining:
1. **`StudioDevLog`**: `OS.AddLogger` ring buffer (350 entries) with 100ms-timeout credential redaction.
2. **`StudioDevTools` (`CanvasLayer` Autoload)**: `F10` slide-out drawer (searchable `ITuningRegistry` tab, live `StudioShaderEditorPanel` tab, and one-click **"Export / Copy for LLM"** Markdown diagnostic report) + backtick (`` ` ``) drop-down console with custom command routing and playtest note capture.
3. **`IsCapturingTextInput`**: Guard so gameplay movement/hotkeys never fire while typing in console or tuning fields.

## Installation / Sync
1. Reference `Studio.Godot.DevTools.csproj` from your game's `<Game>.Godot.csproj` (it transitively references `Studio.SimCore`):
   ```xml
   <ItemGroup>
     <ProjectReference Include="..\..\..\game-studio-kit\libraries\godot\studio-devtools\src\Studio.Godot.DevTools\Studio.Godot.DevTools.csproj" />
   </ItemGroup>
   ```
2. Add a thin autoload script or attach `StudioDevTools` as a Godot Autoload (e.g., `DevTools="*res://scripts/DevToolsBootstrap.cs"` subclassing `StudioDevTools`, or instantiate and add to root in your `AppShell._Ready()`).

## Public API
- `StudioDevTools.Instance` (singleton set in `_Ready`, cleared in `_ExitTree`).
- `ProjectDisplayName`, `ReportOutputPath` (`res://dev-reports/latest.md`), `TuningPresetPath`.
- `BindTuningRegistry(ITuningRegistry registry)` — populates the searchable domain-filtered Tuning tab.
- `ShaderPanel.RegisterShader(new RegisteredShaderEntry(id, displayName, material, params))` — populates the live Shaders tab.
- `SetContextProvider(Func<string> provider)` — injects game-specific state into exported LLM reports.
- `RegisterCommand(string name, Func<string[], string> handler)` — adds commands to the `` ` `` console.
- `LogPlaytestNote(string note)` — records timestamped playtest notes included in reports.
- `IsCapturingTextInput` — check in gameplay `_UnhandledInput` / `_Process` to suppress movement while editing.
- `Logs.RegisterSecret(Environment.GetEnvironmentVariable("MY_API_KEY"))` — redacts custom secrets from captured logs.

## Minimal Wiring Example
```csharp
public override void _Ready()
{
    var dev = new StudioDevTools { ProjectDisplayName = "MyGame" };
    AddChild(dev);
    dev.BindTuningRegistry(_tuning);
    dev.SetContextProvider(() => $"Tick: {_clock.SimulationTick}, Phase: {_state.Phase}");
    dev.RegisterCommand("god", _ => { _state.GodMode = !_state.GodMode; return $"GodMode={_state.GodMode}"; });
}

public override void _Process(double delta)
{
    if (StudioDevTools.Instance?.IsCapturingTextInput == true) return;
    // Handle gameplay movement & hotkeys...
}
```

## Invariants & Gotchas
- Always ensure `OS.RemoveLogger(Logs)` runs on exit (handled automatically in `StudioDevTools._ExitTree()`).
- Add `dev-reports/.gdignore` (or put `dev-reports/` in `.gitignore`) if you don't want Godot scanning exported diagnostic reports.
- In exported builds without `res://project.godot`, `ExportReportToDisk()` automatically falls back to `user://dev-reports/latest.md`.

## Smoke Test
```powershell
dotnet build "C:\Users\Michael\Documents\00 - apps\game-studio-kit\libraries\godot\studio-devtools\src\Studio.Godot.DevTools\Studio.Godot.DevTools.csproj" -p:NuGetAudit=false
```
