---
library: "studio-input-ui"
engine: "godot"
engine_version: "4.7.2 .NET (net8.0)"
version: "0.1.0"
last_verified: "2026-12-21"
---

# Studio.Input & Studio.Godot.InputUi — Agent Integration Guide

## Purpose
Steam-grade controller support and deterministic Godot UI focus management split into two clean assemblies:
1. **`Studio.Input` (pure `.NET 8`, zero Godot refs):** `CardinalStickProcessor` (bowtie diagonal rejection, Schmitt hysteresis, 85ms snapback lockout, DAS repeat), `ControllerSettings` (conflict-swapping rebinds, Nintendo confirm/cancel swap, atomic JSON persistence), `ControllerDeviceClassifier` (Xbox/PlayStation/Nintendo/SteamDeck), and `ControllerGlyphFormatter`.
2. **`Studio.Godot.InputUi` (Godot 4.7.2 C#):** `UiFocusHelper` (`QueueFree`-safe focus checks, `GrabFocusDeferred`, `ScrollContainer.FollowFocus` recursion, explicit vertical/horizontal/two-column focus chains) and `ModalInputGuard` (prevents same-frame confirm/cancel bleed when closing dialogs).

## Installation / Sync
- Reference `Studio.Input.csproj` in your Application/Core layer (if needed headlessly) and `Studio.Godot.InputUi.csproj` in `<Game>.Godot.csproj`:
```xml
<ItemGroup>
  <ProjectReference Include="..\..\..\game-studio-kit\libraries\godot\studio-input-ui\src\Studio.Godot.InputUi\Studio.Godot.InputUi.csproj" />
</ItemGroup>
```

## Public API
- **`Studio.Input`:**
  - `CardinalStickProcessor.Update(rawX, rawY, deltaSec, userDeadzone, mode)` → `StickStepResult(CardinalDirection? ActiveDirection, bool StepTriggered)`
  - `ControllerSettings`: `LoadOrDefault(path, defaults?)`, `SaveAtomic(path, out err, defaults?)`, `Rebind(action, button)`, `SetSwapConfirmCancel(bool)`.
  - `ControllerDeviceClassifier.Classify(deviceName, guid?, vendorId?)` → `ControllerFamily`
  - `ControllerGlyphFormatter.FormatButton(button, family)`, `ResolveEffectiveFamily(...)`, `GetRumbleParams(preset)`.
- **`Studio.Godot.InputUi`:**
  - `UiFocusHelper`: `IsNodeAlive`, `IsControlFocusable`, `ConfigureScrollFollowFocus`, `FindFirstFocusable`, `GrabFocusDeferred`, `GrabFirstFocusableDeferred`, `IsFocusInside`, `WireVerticalList`, `WireHorizontalRow`, `WireSideBySideColumns`.
  - `ModalInputGuard`: `NotifyModalOpened()`, `NotifyModalClosed()`, `IsBlockingUnderlyingInput`.

## Minimal Wiring Example
```csharp
using Studio.Input;
using Studio.Godot.InputUi;

private readonly CardinalStickProcessor _stick = new();
private readonly ModalInputGuard _modals = new();

public override void _Process(double delta)
{
    if (_modals.IsBlockingUnderlyingInput) return;
    var step = _stick.Update(Input.GetJoyAxis(0, JoyAxis.LeftX), Input.GetJoyAxis(0, JoyAxis.LeftY), delta, 0.22f, StickMode.Gated4Way);
    if (step.StepTriggered && step.ActiveDirection is { } dir) MoveGrid(dir);
}

private void OpenMenu(Control panel, IReadOnlyList<Control> buttons)
{
    UiFocusHelper.ConfigureScrollFollowFocus(panel);
    UiFocusHelper.WireVerticalList(buttons);
    UiFocusHelper.GrabFocusDeferred(buttons[0], fallbackRoot: panel);
}
```

## Invariants & Gotchas
- Always call `UiFocusHelper.WireVerticalList` / `WireSideBySideColumns` **after** the controls are added to the scene tree (`IsInsideTree() == true`).
- Always use `GrabFocusDeferred` right after rebuilding a menu container; immediate `GrabFocus()` can fail when prior nodes are `QueueFree()`'d in the same frame.

## Smoke Test
```powershell
dotnet test "C:\Users\Michael\Documents\00 - apps\game-studio-kit\libraries\godot\studio-input-ui\tests\Studio.Input.Tests\Studio.Input.Tests.csproj" -p:NuGetAudit=false
dotnet build "C:\Users\Michael\Documents\00 - apps\game-studio-kit\libraries\godot\studio-input-ui\src\Studio.Godot.InputUi\Studio.Godot.InputUi.csproj" -p:NuGetAudit=false
```
