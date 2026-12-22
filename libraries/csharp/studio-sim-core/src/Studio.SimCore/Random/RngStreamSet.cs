namespace Studio.SimCore.Random;

public sealed record RngStreamSnapshot(string StreamName, ulong State, ulong Inc);

/// <summary>
/// Manages named, subsystem-isolated PCG32 streams derived from a single master seed.
/// Uses ordinal SortedDictionary ordering so state export and hashing are strictly deterministic.
/// </summary>
public sealed class RngStreamSet
{
    private const ulong FnvOffsetBasis = 14695981039346656037UL;
    private const ulong FnvPrime = 1099511628211UL;

    private readonly SortedDictionary<string, Pcg32> _streams = new(StringComparer.Ordinal);

    public ulong MasterSeed { get; }

    public RngStreamSet(ulong masterSeed)
    {
        MasterSeed = masterSeed;
    }

    public RngStreamSet(int masterSeed)
        : this(unchecked((ulong)masterSeed))
    {
    }

    /// <summary>Gets or lazily derives an isolated PCG32 stream for the given ordinal name.</summary>
    public Pcg32 GetStream(string streamName)
    {
        if (string.IsNullOrWhiteSpace(streamName))
            throw new ArgumentException("Stream name cannot be null or whitespace.", nameof(streamName));

        if (!_streams.TryGetValue(streamName, out var rng))
        {
            ulong nameHash = HashStreamName(streamName);
            ulong derivedSeed = SplitMix64(MasterSeed ^ nameHash);
            rng = new Pcg32(derivedSeed, nameHash);
            _streams[streamName] = rng;
        }
        return rng;
    }

    /// <summary>Exports all active streams in canonical ordinal order for persistence or hashing.</summary>
    public IReadOnlyList<RngStreamSnapshot> ExportStates()
    {
        var list = new List<RngStreamSnapshot>(_streams.Count);
        foreach (var (name, rng) in _streams)
        {
            list.Add(new RngStreamSnapshot(name, rng.State, rng.Inc));
        }
        return list;
    }

    /// <summary>Replaces active stream states from a previously exported snapshot.</summary>
    public void RestoreStates(IEnumerable<RngStreamSnapshot> snapshots)
    {
        _streams.Clear();
        foreach (var snap in snapshots)
        {
            _streams[snap.StreamName] = new Pcg32(snap.State, snap.Inc, rawState: true);
        }
    }

    public RngStreamSet Clone()
    {
        var copy = new RngStreamSet(MasterSeed);
        copy.RestoreStates(ExportStates());
        return copy;
    }

    private static ulong HashStreamName(string name)
    {
        ulong hash = FnvOffsetBasis;
        for (int i = 0; i < name.Length; i++)
        {
            char c = name[i];
            hash ^= (byte)(c & 0xFF);
            hash = unchecked(hash * FnvPrime);
            hash ^= (byte)(c >> 8);
            hash = unchecked(hash * FnvPrime);
        }
        return hash;
    }

    private static ulong SplitMix64(ulong x)
    {
        x = unchecked(x + 0x9E3779B97F4A7C15UL);
        x = unchecked((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9UL);
        x = unchecked((x ^ (x >> 27)) * 0x94D049BB133111EBUL);
        return x ^ (x >> 31);
    }
}
