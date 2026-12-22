using Studio.SimCore.Random;

namespace Studio.SimCore.Determinism;

/// <summary>
/// Deterministic 64-bit FNV-1a state checksum builder for replay verification and save integrity.
/// </summary>
public struct StateHashBuilder
{
    private const ulong FnvOffsetBasis = 14695981039346656037UL;
    private const ulong FnvPrime = 1099511628211UL;

    private ulong _hash;

    public StateHashBuilder()
    {
        _hash = FnvOffsetBasis;
    }

    public readonly ulong Value => _hash;

    public void MixByte(byte value)
    {
        _hash ^= value;
        _hash = unchecked(_hash * FnvPrime);
    }

    public void MixBool(bool value) => MixByte(value ? (byte)1 : (byte)0);

    public void MixInt32(int value) => MixUInt64((uint)value);

    public void MixInt64(long value) => MixUInt64((ulong)value);

    public void MixUInt64(ulong value)
    {
        for (int i = 0; i < 8; i++)
        {
            _hash ^= (byte)(value & 0xFF);
            _hash = unchecked(_hash * FnvPrime);
            value >>= 8;
        }
    }

    /// <summary>Rounds floating-point values to a fixed decimal precision before mixing to prevent drift.</summary>
    public void MixDouble(double value, int decimalPlaces = 6)
    {
        double rounded = Math.Round(value, decimalPlaces, MidpointRounding.AwayFromZero);
        if (rounded == 0.0) rounded = 0.0; // Normalize -0.0 to +0.0
        MixInt64(BitConverter.DoubleToInt64Bits(rounded));
    }

    public void MixString(string? value)
    {
        if (value is null)
        {
            MixInt32(-1);
            return;
        }

        MixInt32(value.Length);
        for (int i = 0; i < value.Length; i++)
        {
            char ch = value[i];
            MixByte((byte)(ch & 0xFF));
            MixByte((byte)(ch >> 8));
        }
    }

    public void MixStableId(StableId id) => MixString(id.Value);

    public void MixRngStreams(RngStreamSet streams)
    {
        var snapshots = streams.ExportStates();
        MixInt32(snapshots.Count);
        for (int i = 0; i < snapshots.Count; i++)
        {
            var s = snapshots[i];
            MixString(s.StreamName);
            MixUInt64(s.State);
            MixUInt64(s.Inc);
        }
    }
}
