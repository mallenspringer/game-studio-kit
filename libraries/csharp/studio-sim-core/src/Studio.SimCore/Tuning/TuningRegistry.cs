using System.Globalization;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Studio.SimCore.Tuning;

public sealed record TuningPreset(
    [property: JsonPropertyName("preset_id")] string PresetId,
    [property: JsonPropertyName("schema_version")] int SchemaVersion,
    [property: JsonPropertyName("description")] string Description,
    [property: JsonPropertyName("overrides")] Dictionary<string, object> Overrides
);

public interface ITuningRegistry
{
    event Action<ITuningParameter>? ParameterChanged;

    void Register(ITuningParameter parameter);
    ITuningParameter? GetRaw(string key);
    ITuningParameter<T>? Get<T>(string key) where T : IComparable<T>;
    T GetEffective<T>(string key, T fallback) where T : IComparable<T>;
    IReadOnlyList<ITuningParameter> GetAll();
    IReadOnlyList<ITuningParameter> GetByDomain(string domain);
    IReadOnlyList<string> GetAllDomains();

    TuningValidationResult StageValue(string key, object value);
    int ApplyBoundary(TuningApplyBoundary boundary);
    void ResetAllToDefault();

    string ExportPreset(string presetId, string description, bool onlyModified = false);
    TuningValidationResult ImportPreset(string json);
}

/// <summary>
/// Domain-grouped, bounds-validated tuning registry with atomic JSON preset import/export.
/// Pure C# so it works identically in headless tests, CLI sweeps, and in-game Godot dev drawers.
/// </summary>
public sealed class TuningRegistry : ITuningRegistry
{
    private readonly Dictionary<string, ITuningParameter> _parameters = new(StringComparer.Ordinal);

    public event Action<ITuningParameter>? ParameterChanged;

    public void Register(ITuningParameter parameter)
    {
        ArgumentNullException.ThrowIfNull(parameter);
        _parameters[parameter.Key] = parameter;
    }

    public ITuningParameter? GetRaw(string key) =>
        _parameters.TryGetValue(key, out var param) ? param : null;

    public ITuningParameter<T>? Get<T>(string key) where T : IComparable<T> =>
        _parameters.TryGetValue(key, out var param) ? param as ITuningParameter<T> : null;

    public T GetEffective<T>(string key, T fallback) where T : IComparable<T> =>
        Get<T>(key) is { } p ? p.EffectiveValue : fallback;

    public IReadOnlyList<ITuningParameter> GetAll() =>
        _parameters.Values.OrderBy(p => p.Domain, StringComparer.OrdinalIgnoreCase)
            .ThenBy(p => p.Key, StringComparer.Ordinal).ToList();

    public IReadOnlyList<ITuningParameter> GetByDomain(string domain) =>
        _parameters.Values
            .Where(p => string.Equals(p.Domain, domain, StringComparison.OrdinalIgnoreCase))
            .OrderBy(p => p.Key, StringComparer.Ordinal)
            .ToList();

    public IReadOnlyList<string> GetAllDomains() =>
        _parameters.Values.Select(p => p.Domain)
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .OrderBy(d => d, StringComparer.OrdinalIgnoreCase)
            .ToList();

    public TuningValidationResult StageValue(string key, object value)
    {
        var param = GetRaw(key);
        if (param is null)
            return TuningValidationResult.Failure($"Parameter '{key}' not found in registry.");

        var result = param.StageObject(value);
        if (result.IsValid)
        {
            ParameterChanged?.Invoke(param);
        }
        return result;
    }

    public int ApplyBoundary(TuningApplyBoundary boundary)
    {
        int applied = 0;
        foreach (var param in _parameters.Values)
        {
            if (param.ApplyBoundary == boundary && param.HasPendingChange)
            {
                param.ApplyStaged();
                applied++;
                ParameterChanged?.Invoke(param);
            }
        }
        return applied;
    }

    public void ResetAllToDefault()
    {
        foreach (var param in _parameters.Values)
        {
            param.ResetToDefault();
            ParameterChanged?.Invoke(param);
        }
    }

    public string ExportPreset(string presetId, string description, bool onlyModified = false)
    {
        var overrides = new Dictionary<string, object>(StringComparer.Ordinal);
        foreach (var param in GetAll())
        {
            if (!onlyModified || !Equals(param.RawStagedValue, param.RawDefaultValue))
            {
                overrides[param.Key] = param.RawStagedValue;
            }
        }

        var preset = new TuningPreset(presetId, 1, description, overrides);
        return JsonSerializer.Serialize(preset, new JsonSerializerOptions { WriteIndented = true });
    }

    public TuningValidationResult ImportPreset(string json)
    {
        TuningPreset? preset;
        try
        {
            preset = JsonSerializer.Deserialize<TuningPreset>(json);
            if (preset is null || preset.Overrides is null)
                return TuningValidationResult.Failure("Invalid or empty preset JSON.");
        }
        catch (Exception ex)
        {
            return TuningValidationResult.Failure($"JSON deserialization error: {ex.Message}");
        }

        // Phase 1: Validate all entries before mutating any parameter (atomic import).
        var resolvedEntries = new List<(ITuningParameter Param, object Value)>(preset.Overrides.Count);
        foreach (var (key, rawVal) in preset.Overrides)
        {
            var param = GetRaw(key);
            if (param is null)
                return TuningValidationResult.Failure($"Unknown parameter key '{key}' in preset.");

            if (!TryExtractValue(rawVal, param.ValueType, out var typed, out var parseErr))
                return TuningValidationResult.Failure($"Invalid value for '{key}': {parseErr}");

            // Validate bounds via temporary check without mutating state
            var check = ValidateWithoutMutating(param, typed!);
            if (!check.IsValid)
                return TuningValidationResult.Failure($"Parameter '{key}': {check.ErrorMessage}");

            resolvedEntries.Add((param, typed!));
        }

        // Phase 2: Commit all validated overrides.
        foreach (var (param, typed) in resolvedEntries)
        {
            param.StageObject(typed);
            ParameterChanged?.Invoke(param);
        }

        return TuningValidationResult.Success();
    }

    private static bool TryExtractValue(object rawVal, Type targetType, out object? value, out string error)
    {
        error = string.Empty;
        try
        {
            if (rawVal is JsonElement elem)
            {
                if (targetType == typeof(float) && elem.ValueKind == JsonValueKind.Number) { value = elem.GetSingle(); return true; }
                if (targetType == typeof(double) && elem.ValueKind == JsonValueKind.Number) { value = elem.GetDouble(); return true; }
                if (targetType == typeof(int) && elem.ValueKind == JsonValueKind.Number) { value = elem.GetInt32(); return true; }
                if (targetType == typeof(long) && elem.ValueKind == JsonValueKind.Number) { value = elem.GetInt64(); return true; }
                if (targetType == typeof(bool) && (elem.ValueKind is JsonValueKind.True or JsonValueKind.False)) { value = elem.GetBoolean(); return true; }
                if (targetType == typeof(string) && elem.ValueKind == JsonValueKind.String) { value = elem.GetString()!; return true; }
                error = $"Expected {targetType.Name} but JSON element was {elem.ValueKind}.";
                value = null;
                return false;
            }

            value = Convert.ChangeType(rawVal, targetType, CultureInfo.InvariantCulture);
            return true;
        }
        catch (Exception ex)
        {
            error = ex.Message;
            value = null;
            return false;
        }
    }

    private static TuningValidationResult ValidateWithoutMutating(ITuningParameter param, object typedValue)
    {
        if (typedValue is IComparable cmp)
        {
            if (cmp.CompareTo(param.RawMinValue) < 0)
                return TuningValidationResult.Failure($"Value {typedValue} is below minimum ({param.RawMinValue}).");
            if (cmp.CompareTo(param.RawMaxValue) > 0)
                return TuningValidationResult.Failure($"Value {typedValue} exceeds maximum ({param.RawMaxValue}).");
        }
        return TuningValidationResult.Success();
    }
}
