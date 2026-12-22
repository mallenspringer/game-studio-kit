using Studio.Input;
using Xunit;

namespace Studio.Input.Tests;

public sealed class InputTests
{
    [Fact]
    public void CardinalStickProcessor_RejectsDiagonals_AndBlocksSnapback()
    {
        var proc = new CardinalStickProcessor();

        // 45-degree diagonal is rejected in Gated4Way mode
        for (int i = 0; i < 10; i++)
        {
            var diag = proc.Update(0.75f, 0.75f, 0.016, 0.22f, StickMode.Gated4Way);
            Assert.False(diag.StepTriggered);
            Assert.Null(diag.ActiveDirection);
        }

        // Clean East deflection settles after 28ms and fires once
        var s1 = proc.Update(0.9f, 0.0f, 0.016, 0.22f, StickMode.Gated4Way);
        Assert.False(s1.StepTriggered);
        var s2 = proc.Update(0.9f, 0.0f, 0.016, 0.22f, StickMode.Gated4Way);
        Assert.True(s2.StepTriggered);
        Assert.Equal(CardinalDirection.East, s2.ActiveDirection);

        // Release to neutral starts 85ms opposite-axis snapback lockout
        var rel = proc.Update(0.0f, 0.0f, 0.016, 0.22f, StickMode.Gated4Way);
        Assert.Null(rel.ActiveDirection);

        // Moderate opposite-direction spring bounce (West < 0.82) within 85ms is suppressed
        var bounce1 = proc.Update(-0.65f, 0.0f, 0.020, 0.22f, StickMode.Gated4Way);
        var bounce2 = proc.Update(-0.65f, 0.0f, 0.020, 0.22f, StickMode.Gated4Way);
        Assert.False(bounce1.StepTriggered);
        Assert.False(bounce2.StepTriggered);

        // After lockout clears, West triggers cleanly
        proc.Update(0.0f, 0.0f, 0.060, 0.22f, StickMode.Gated4Way);
        proc.Update(-0.9f, 0.0f, 0.016, 0.22f, StickMode.Gated4Way);
        var deliberate = proc.Update(-0.9f, 0.0f, 0.016, 0.22f, StickMode.Gated4Way);
        Assert.True(deliberate.StepTriggered);
        Assert.Equal(CardinalDirection.West, deliberate.ActiveDirection);
    }

    [Fact]
    public void CardinalStickProcessor_FiresDasRepeatWhenHeld()
    {
        var proc = new CardinalStickProcessor();
        // Settle initial South step
        proc.Update(0f, 0.9f, 0.030, 0.22f, StickMode.Gated4Way);

        // Held below DAS initial delay (0.24s) does not repeat
        Assert.False(proc.Update(0f, 0.9f, 0.20, 0.22f, StickMode.Gated4Way).StepTriggered);

        // Crossing 0.24s triggers repeat
        var repeat1 = proc.Update(0f, 0.9f, 0.05, 0.22f, StickMode.Gated4Way);
        Assert.True(repeat1.StepTriggered);
        Assert.Equal(CardinalDirection.South, repeat1.ActiveDirection);

        // Subsequent repeat fires at 0.13s interval
        var repeat2 = proc.Update(0f, 0.9f, 0.14, 0.22f, StickMode.Gated4Way);
        Assert.True(repeat2.StepTriggered);
    }

    [Fact]
    public void ControllerDeviceClassifier_AndGlyphFormatter_MapFamiliesAccurately()
    {
        Assert.Equal(ControllerFamily.PlayStation, ControllerDeviceClassifier.Classify("DualSense Wireless Controller"));
        Assert.Equal(ControllerFamily.Nintendo, ControllerDeviceClassifier.Classify("Nintendo Switch Pro Controller"));
        Assert.Equal(ControllerFamily.SteamDeck, ControllerDeviceClassifier.Classify("Steam Deck", vendorId: ControllerDeviceClassifier.VendorValve));
        Assert.Equal(ControllerFamily.Xbox, ControllerDeviceClassifier.Classify("Xbox Series X Controller"));

        Assert.Equal("✕", ControllerGlyphFormatter.FormatButton(GamepadButtonCode.South, ControllerFamily.PlayStation));
        Assert.Equal("B", ControllerGlyphFormatter.FormatButton(GamepadButtonCode.South, ControllerFamily.Nintendo));
        Assert.Equal("A", ControllerGlyphFormatter.FormatButton(GamepadButtonCode.South, ControllerFamily.Xbox));
    }

    [Fact]
    public void ControllerSettings_SwapsConflicts_AndPersistsAtomically()
    {
        string tempPath = Path.Combine(Path.GetTempPath(), $"studio_ctrl_{Guid.NewGuid():N}.json");
        try
        {
            var settings = new ControllerSettings();
            settings.SetSwapConfirmCancel(true);
            Assert.True(settings.SwapConfirmCancel);
            Assert.Equal(GamepadButtonCode.East, settings.GetBinding("confirm"));
            Assert.Equal(GamepadButtonCode.South, settings.GetBinding("cancel"));

            // Conflict-swapping rebind: binding "menu" to East swaps "confirm" to North
            settings.Rebind("menu", GamepadButtonCode.East);
            Assert.Equal(GamepadButtonCode.East, settings.GetBinding("menu"));
            Assert.Equal(GamepadButtonCode.North, settings.GetBinding("confirm"));

            Assert.True(settings.SaveAtomic(tempPath, out _));
            var reloaded = ControllerSettings.LoadOrDefault(tempPath);
            Assert.Equal(GamepadButtonCode.East, reloaded.GetBinding("menu"));
            Assert.Equal(GamepadButtonCode.North, reloaded.GetBinding("confirm"));
        }
        finally
        {
            if (File.Exists(tempPath)) File.Delete(tempPath);
        }
    }
}
