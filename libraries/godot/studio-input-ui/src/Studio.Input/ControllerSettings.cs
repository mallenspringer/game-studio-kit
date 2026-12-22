using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Studio.Input;

public enum InputDeviceMode
{
    KeyboardMouse,
    Gamepad
}

public enum ControllerFamily
{
    Xbox,
    PlayStation,
    Nintendo,
    SteamDeck
}

public enum GlyphOverrideMode
{
    Auto,
    Xbox,
    PlayStation,
    Nintendo,
    SteamDeck,
    Keyboard
}

public enum StickMode
{
    Gated4Way,
    DpadOnly,
    Standard
}

public enum GamepadButtonCode
{
    South = 0,
    East = 1,
    West = 2,
    North = 3,
    Back = 4,
    Start = 6,
    LeftStick = 7,
    RightStick = 8,
    LeftShoulder = 9,
    RightShoulder = 10,
    DpadUp = 11,
    DpadDown = 12,
    DpadLeft = 13,
    DpadRight = 14,
    LeftTrigger = 100,
    RightTrigger = 101
}

public enum RumblePreset
{
    LightTick,
    Confirm,
    HeavyHit,
    Alert,
    TestPulse
}

/// <summary>
/// Presentation-layer controller preferences, conflict-swapping rebinds, confirm/cancel swap,
/// and atomic JSON persistence decoupled from game-specific save files.
/// </summary>
public sealed class ControllerSettings
{
    public const string DefaultConfirmAction = "confirm";
    public const string DefaultCancelAction = "cancel";

    public const float MinDeadzone = 0.10f;
    public const float MaxDeadzone = 0.45f;
    public const float DefaultDeadzone = 0.22f;

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
        Converters = { new JsonStringEnumConverter() }
    };

    public GlyphOverrideMode GlyphOverride { get; set; } = GlyphOverrideMode.Auto;
    public StickMode LeftStickMode { get; set; } = StickMode.Gated4Way;
    public bool SwapConfirmCancel { get; set; }
    public float LeftStickDeadzone { get; set; } = DefaultDeadzone;
    public bool VibrationEnabled { get; set; } = true;
    public bool AutoPauseOnDisconnect { get; set; } = true;
    public Dictionary<string, GamepadButtonCode> Bindings { get; set; } = CreateStandardDefaults();

    public static Dictionary<string, GamepadButtonCode> CreateStandardDefaults() => new(StringComparer.Ordinal)
    {
        [DefaultConfirmAction] = GamepadButtonCode.South,
        [DefaultCancelAction] = GamepadButtonCode.East,
        ["action_primary"] = GamepadButtonCode.West,
        ["menu"] = GamepadButtonCode.North,
        ["map"] = GamepadButtonCode.Back,
        ["pause"] = GamepadButtonCode.Start,
        ["tab_prev"] = GamepadButtonCode.LeftShoulder,
        ["tab_next"] = GamepadButtonCode.RightShoulder
    };

    public GamepadButtonCode GetBinding(string actionName, IReadOnlyDictionary<string, GamepadButtonCode>? defaults = null)
    {
        if (Bindings.TryGetValue(actionName, out var code)) return code;
        var fallback = defaults ?? CreateStandardDefaults();
        return fallback.TryGetValue(actionName, out var defCode) ? defCode : GamepadButtonCode.South;
    }

    public void SetSwapConfirmCancel(
        bool swap,
        string confirmAction = DefaultConfirmAction,
        string cancelAction = DefaultCancelAction,
        IReadOnlyDictionary<string, GamepadButtonCode>? defaults = null)
    {
        EnsureAllBindings(defaults);
        SwapConfirmCancel = swap;

        if (swap)
        {
            Rebind(confirmAction, GamepadButtonCode.East, defaults);
            Rebind(cancelAction, GamepadButtonCode.South, defaults);
        }
        else
        {
            Rebind(confirmAction, GamepadButtonCode.South, defaults);
            Rebind(cancelAction, GamepadButtonCode.East, defaults);
        }

        SyncSwapFlag(confirmAction, cancelAction, defaults);
    }

    public void Rebind(
        string actionName,
        GamepadButtonCode newButton,
        IReadOnlyDictionary<string, GamepadButtonCode>? defaults = null,
        string confirmAction = DefaultConfirmAction,
        string cancelAction = DefaultCancelAction)
    {
        EnsureAllBindings(defaults);
        GamepadButtonCode previousButton = GetBinding(actionName, defaults);
        if (previousButton == newButton)
        {
            SyncSwapFlag(confirmAction, cancelAction, defaults);
            return;
        }

        string? conflictingAction = null;
        foreach (var kv in Bindings)
        {
            if (!string.Equals(kv.Key, actionName, StringComparison.Ordinal) && kv.Value == newButton)
            {
                conflictingAction = kv.Key;
                break;
            }
        }

        if (conflictingAction is not null)
        {
            Bindings[conflictingAction] = previousButton;
        }

        Bindings[actionName] = newButton;
        SyncSwapFlag(confirmAction, cancelAction, defaults);
    }

    public void EnsureAllBindings(IReadOnlyDictionary<string, GamepadButtonCode>? defaults = null)
    {
        Bindings ??= new Dictionary<string, GamepadButtonCode>(StringComparer.Ordinal);
        if (Bindings.Comparer != StringComparer.Ordinal)
        {
            Bindings = new Dictionary<string, GamepadButtonCode>(Bindings, StringComparer.Ordinal);
        }

        foreach (var (key, val) in defaults ?? CreateStandardDefaults())
        {
            if (!Bindings.ContainsKey(key))
            {
                Bindings[key] = val;
            }
        }
    }

    public void ClampValues(IReadOnlyDictionary<string, GamepadButtonCode>? defaults = null)
    {
        if (float.IsNaN(LeftStickDeadzone) || float.IsInfinity(LeftStickDeadzone))
            LeftStickDeadzone = DefaultDeadzone;
        LeftStickDeadzone = Math.Clamp(LeftStickDeadzone, MinDeadzone, MaxDeadzone);
        EnsureAllBindings(defaults);
        SyncSwapFlag(DefaultConfirmAction, DefaultCancelAction, defaults);
    }

    public void ResetToDefaults(IReadOnlyDictionary<string, GamepadButtonCode>? defaults = null)
    {
        GlyphOverride = GlyphOverrideMode.Auto;
        LeftStickMode = StickMode.Gated4Way;
        SwapConfirmCancel = false;
        LeftStickDeadzone = DefaultDeadzone;
        VibrationEnabled = true;
        AutoPauseOnDisconnect = true;
        Bindings = new Dictionary<string, GamepadButtonCode>(defaults ?? CreateStandardDefaults(), StringComparer.Ordinal);
    }

    private void SyncSwapFlag(string confirmAction, string cancelAction, IReadOnlyDictionary<string, GamepadButtonCode>? defaults)
    {
        if (Bindings.ContainsKey(confirmAction) && Bindings.ContainsKey(cancelAction))
        {
            SwapConfirmCancel = GetBinding(confirmAction, defaults) == GamepadButtonCode.East
                                && GetBinding(cancelAction, defaults) == GamepadButtonCode.South;
        }
    }

    public static ControllerSettings LoadOrDefault(string path, IReadOnlyDictionary<string, GamepadButtonCode>? defaults = null)
    {
        try
        {
            if (File.Exists(path))
            {
                var loaded = JsonSerializer.Deserialize<ControllerSettings>(File.ReadAllText(path, Encoding.UTF8), JsonOptions);
                if (loaded is not null)
                {
                    loaded.ClampValues(defaults);
                    return loaded;
                }
            }
        }
        catch
        {
            // Fall back cleanly to defaults if corrupt/unreadable.
        }

        var def = new ControllerSettings();
        def.ResetToDefaults(defaults);
        return def;
    }

    public bool SaveAtomic(string path, out string error, IReadOnlyDictionary<string, GamepadButtonCode>? defaults = null)
    {
        error = string.Empty;
        try
        {
            ClampValues(defaults);
            string? dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

            string tmp = path + ".tmp";
            File.WriteAllText(tmp, JsonSerializer.Serialize(this, JsonOptions), Encoding.UTF8);
            File.Move(tmp, path, overwrite: true);
            return true;
        }
        catch (Exception ex)
        {
            error = ex.Message;
            return false;
        }
    }
}
