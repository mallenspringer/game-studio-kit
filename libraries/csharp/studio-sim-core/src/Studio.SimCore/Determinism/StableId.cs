namespace Studio.SimCore.Determinism;

/// <summary>
/// Culture- and platform-independent ordinal string identifier for deterministic tie-breaking.
/// </summary>
public readonly record struct StableId(string Value) : IComparable<StableId>
{
    public static readonly StableId Empty = new(string.Empty);

    public bool IsEmpty => string.IsNullOrEmpty(Value);

    public int CompareTo(StableId other) =>
        StringComparer.Ordinal.Compare(Value ?? string.Empty, other.Value ?? string.Empty);

    public override string ToString() => Value ?? string.Empty;
}
