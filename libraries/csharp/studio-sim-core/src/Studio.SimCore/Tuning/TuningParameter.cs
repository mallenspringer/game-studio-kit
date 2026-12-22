namespace Studio.SimCore.Tuning;

public enum TuningApplyBoundary
{
    Live,
    NextEncounter,
    NextDay,
    NewSession
}

public sealed record TuningValidationResult(bool IsValid, string? ErrorMessage = null)
{
    public static TuningValidationResult Success() => new(true, null);
    public static TuningValidationResult Failure(string message) => new(false, message);
}

public interface ITuningParameter
{
    string Key { get; }
    string Domain { get; }
    string Label { get; }
    string Description { get; }
    string Units { get; }
    TuningApplyBoundary ApplyBoundary { get; }
    Type ValueType { get; }

    object RawDefaultValue { get; }
    object RawEffectiveValue { get; }
    object RawStagedValue { get; }
    object RawMinValue { get; }
    object RawMaxValue { get; }

    bool HasPendingChange { get; }

    TuningValidationResult StageObject(object value);
    void ApplyStaged();
    void ResetToDefault();
}

public interface ITuningParameter<T> : ITuningParameter
{
    T DefaultValue { get; }
    T EffectiveValue { get; }
    T StagedValue { get; }
    T MinValue { get; }
    T MaxValue { get; }

    TuningValidationResult Validate(T proposedValue);
    TuningValidationResult Stage(T proposedValue);
}

/// <summary>
/// Typed, bounds-validated tuning parameter supporting Live and boundary-staged application.
/// </summary>
public sealed class TuningParameter<T> : ITuningParameter<T> where T : IComparable<T>
{
    public string Key { get; }
    public string Domain { get; }
    public string Label { get; }
    public string Description { get; }
    public string Units { get; }
    public T DefaultValue { get; }
    public T EffectiveValue { get; private set; }
    public T StagedValue { get; private set; }
    public T MinValue { get; }
    public T MaxValue { get; }
    public TuningApplyBoundary ApplyBoundary { get; }
    public Type ValueType => typeof(T);

    public object RawDefaultValue => DefaultValue!;
    public object RawEffectiveValue => EffectiveValue!;
    public object RawStagedValue => StagedValue!;
    public object RawMinValue => MinValue!;
    public object RawMaxValue => MaxValue!;
    public bool HasPendingChange => !Equals(StagedValue, EffectiveValue);

    public TuningParameter(
        string key,
        string label,
        string description,
        T defaultValue,
        T minValue,
        T maxValue,
        TuningApplyBoundary applyBoundary = TuningApplyBoundary.Live,
        string domain = "General",
        string units = "")
    {
        if (string.IsNullOrWhiteSpace(key))
            throw new ArgumentException("Parameter key must not be empty.", nameof(key));
        if (minValue.CompareTo(maxValue) > 0)
            throw new ArgumentException("MinValue cannot exceed MaxValue.");
        if (defaultValue.CompareTo(minValue) < 0 || defaultValue.CompareTo(maxValue) > 0)
            throw new ArgumentOutOfRangeException(nameof(defaultValue), "DefaultValue must be within [MinValue, MaxValue].");

        Key = key;
        Domain = domain;
        Label = label;
        Description = description;
        Units = units;
        DefaultValue = defaultValue;
        EffectiveValue = defaultValue;
        StagedValue = defaultValue;
        MinValue = minValue;
        MaxValue = maxValue;
        ApplyBoundary = applyBoundary;
    }

    public TuningValidationResult Validate(T proposedValue)
    {
        if (proposedValue.CompareTo(MinValue) < 0)
            return TuningValidationResult.Failure($"Value {proposedValue} is below minimum ({MinValue}).");
        if (proposedValue.CompareTo(MaxValue) > 0)
            return TuningValidationResult.Failure($"Value {proposedValue} exceeds maximum ({MaxValue}).");
        return TuningValidationResult.Success();
    }

    public TuningValidationResult Stage(T proposedValue)
    {
        var validation = Validate(proposedValue);
        if (!validation.IsValid) return validation;

        StagedValue = proposedValue;
        if (ApplyBoundary == TuningApplyBoundary.Live)
        {
            EffectiveValue = proposedValue;
        }
        return TuningValidationResult.Success();
    }

    public TuningValidationResult StageObject(object value)
    {
        try
        {
            T converted = (T)Convert.ChangeType(value, typeof(T), System.Globalization.CultureInfo.InvariantCulture);
            return Stage(converted);
        }
        catch (Exception ex)
        {
            return TuningValidationResult.Failure($"Cannot convert value to {typeof(T).Name}: {ex.Message}");
        }
    }

    public void ApplyStaged() => EffectiveValue = StagedValue;

    public void ResetToDefault()
    {
        StagedValue = DefaultValue;
        EffectiveValue = DefaultValue;
    }
}
