namespace Studio.Input;

/// <summary>
/// Classifies SDL2/Godot controller names and USB vendor IDs into prompt glyph families.
/// </summary>
public static class ControllerDeviceClassifier
{
    public const int VendorSony = 0x054C;
    public const int VendorNintendo = 0x057E;
    public const int VendorValve = 0x28DE;
    public const int VendorMicrosoft = 0x045E;

    public static ControllerFamily Classify(string? deviceName, string? guid = null, int? vendorId = null)
    {
        if (vendorId.HasValue)
        {
            switch (vendorId.Value)
            {
                case VendorSony: return ControllerFamily.PlayStation;
                case VendorNintendo: return ControllerFamily.Nintendo;
                case VendorValve: return ControllerFamily.SteamDeck;
                case VendorMicrosoft: return ControllerFamily.Xbox;
            }
        }

        string name = deviceName?.Trim() ?? string.Empty;
        if (name.Length > 0)
        {
            if (ContainsAny(name, "steam deck", "neptune")) return ControllerFamily.SteamDeck;
            if (ContainsAny(name, "xbox", "xinput", "microsoft")) return ControllerFamily.Xbox;
            if (ContainsAny(name, "dualsense", "dualshock", "ps5", "ps4", "ps3", "playstation", "sony", "wireless controller"))
                return ControllerFamily.PlayStation;
            if (ContainsAny(name, "nintendo", "switch", "joy-con", "joycon", "pro controller", "snes"))
                return ControllerFamily.Nintendo;
        }

        _ = guid;
        return ControllerFamily.Xbox;
    }

    private static bool ContainsAny(string haystack, params string[] needles)
    {
        foreach (string n in needles)
        {
            if (haystack.Contains(n, StringComparison.OrdinalIgnoreCase)) return true;
        }
        return false;
    }
}

/// <summary>
/// Pure-C# formatter for Xbox/PlayStation/Nintendo/SteamDeck button glyphs and rumble presets.
/// </summary>
public static class ControllerGlyphFormatter
{
    public static ControllerFamily? ResolveEffectiveFamily(
        GlyphOverrideMode overrideMode,
        InputDeviceMode activeMode,
        ControllerFamily detectedFamily) => overrideMode switch
    {
        GlyphOverrideMode.Keyboard => null,
        GlyphOverrideMode.Xbox => ControllerFamily.Xbox,
        GlyphOverrideMode.PlayStation => ControllerFamily.PlayStation,
        GlyphOverrideMode.Nintendo => ControllerFamily.Nintendo,
        GlyphOverrideMode.SteamDeck => ControllerFamily.SteamDeck,
        _ => activeMode == InputDeviceMode.Gamepad ? detectedFamily : null
    };

    public static string FormatButton(GamepadButtonCode button, ControllerFamily family) => family switch
    {
        ControllerFamily.PlayStation => button switch
        {
            GamepadButtonCode.South => "✕",
            GamepadButtonCode.East => "○",
            GamepadButtonCode.West => "□",
            GamepadButtonCode.North => "△",
            GamepadButtonCode.Back => "Share",
            GamepadButtonCode.Start => "Options",
            GamepadButtonCode.LeftStick => "L3",
            GamepadButtonCode.RightStick => "R3",
            GamepadButtonCode.LeftShoulder => "L1",
            GamepadButtonCode.RightShoulder => "R1",
            GamepadButtonCode.LeftTrigger => "L2",
            GamepadButtonCode.RightTrigger => "R2",
            GamepadButtonCode.DpadUp => "D-Up",
            GamepadButtonCode.DpadDown => "D-Down",
            GamepadButtonCode.DpadLeft => "D-Left",
            GamepadButtonCode.DpadRight => "D-Right",
            _ => button.ToString()
        },
        ControllerFamily.Nintendo => button switch
        {
            GamepadButtonCode.South => "B",
            GamepadButtonCode.East => "A",
            GamepadButtonCode.West => "Y",
            GamepadButtonCode.North => "X",
            GamepadButtonCode.Back => "-",
            GamepadButtonCode.Start => "+",
            GamepadButtonCode.LeftStick => "L3",
            GamepadButtonCode.RightStick => "R3",
            GamepadButtonCode.LeftShoulder => "L",
            GamepadButtonCode.RightShoulder => "R",
            GamepadButtonCode.LeftTrigger => "ZL",
            GamepadButtonCode.RightTrigger => "ZR",
            GamepadButtonCode.DpadUp => "D-Up",
            GamepadButtonCode.DpadDown => "D-Down",
            GamepadButtonCode.DpadLeft => "D-Left",
            GamepadButtonCode.DpadRight => "D-Right",
            _ => button.ToString()
        },
        _ => button switch
        {
            GamepadButtonCode.South => "A",
            GamepadButtonCode.East => "B",
            GamepadButtonCode.West => "X",
            GamepadButtonCode.North => "Y",
            GamepadButtonCode.Back => "View",
            GamepadButtonCode.Start => "Menu",
            GamepadButtonCode.LeftStick => "LS",
            GamepadButtonCode.RightStick => "RS",
            GamepadButtonCode.LeftShoulder => "LB",
            GamepadButtonCode.RightShoulder => "RB",
            GamepadButtonCode.LeftTrigger => "LT",
            GamepadButtonCode.RightTrigger => "RT",
            GamepadButtonCode.DpadUp => "D-Up",
            GamepadButtonCode.DpadDown => "D-Down",
            GamepadButtonCode.DpadLeft => "D-Left",
            GamepadButtonCode.DpadRight => "D-Right",
            _ => button.ToString()
        }
    };

    public static (float Weak, float Strong, float DurationSec) GetRumbleParams(RumblePreset preset) => preset switch
    {
        RumblePreset.LightTick => (0.25f, 0.08f, 0.10f),
        RumblePreset.Confirm => (0.35f, 0.20f, 0.14f),
        RumblePreset.HeavyHit => (0.55f, 0.65f, 0.24f),
        RumblePreset.Alert => (0.50f, 0.45f, 0.22f),
        RumblePreset.TestPulse => (0.50f, 0.40f, 0.25f),
        _ => (0.35f, 0.35f, 0.18f)
    };
}
