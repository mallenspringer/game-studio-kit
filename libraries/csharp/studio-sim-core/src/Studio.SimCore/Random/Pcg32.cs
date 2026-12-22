using System.Text.Json.Serialization;

namespace Studio.SimCore.Random;

/// <summary>
/// Deterministic PCG32 (XSH-RR) pseudorandom number generator.
/// Produces identical sequences across runtimes and CPU architectures.
/// </summary>
public sealed class Pcg32
{
    [JsonPropertyName("state")]
    public ulong State { get; set; }

    [JsonPropertyName("inc")]
    public ulong Inc { get; set; }

    public Pcg32()
    {
        State = 0x853c49e6748fea9bUL;
        Inc = 0xda3e39cb94b95bdbUL;
    }

    public Pcg32(ulong seed, ulong streamId)
    {
        State = 0UL;
        Inc = (streamId << 1) | 1UL;
        NextUInt32();
        State = unchecked(State + seed);
        NextUInt32();
    }

    public Pcg32(ulong state, ulong inc, bool rawState)
    {
        _ = rawState;
        State = state;
        Inc = inc | 1UL;
    }

    public Pcg32 Clone() => new(State, Inc, rawState: true);

    public uint NextUInt32()
    {
        ulong oldState = State;
        State = unchecked(oldState * 6364136223846793005UL + Inc);
        uint xorshifted = (uint)(((oldState >> 18) ^ oldState) >> 27);
        int rot = (int)(oldState >> 59);
        return (xorshifted >> rot) | (xorshifted << ((-rot) & 31));
    }

    /// <summary>Unbiased integer in [0, maxExclusive).</summary>
    public int NextInt(int maxExclusive)
    {
        if (maxExclusive <= 0)
            throw new ArgumentOutOfRangeException(nameof(maxExclusive));
        if (maxExclusive == 1)
            return 0;

        uint bound = (uint)maxExclusive;
        uint threshold = unchecked((uint)(-(int)bound)) % bound;
        while (true)
        {
            uint r = NextUInt32();
            if (r >= threshold)
                return (int)(r % bound);
        }
    }

    /// <summary>Unbiased integer in [minInclusive, maxExclusive).</summary>
    public int NextInt(int minInclusive, int maxExclusive)
    {
        if (minInclusive >= maxExclusive)
            throw new ArgumentOutOfRangeException(nameof(minInclusive));
        return minInclusive + NextInt(maxExclusive - minInclusive);
    }

    /// <summary>Unbiased 64-bit integer in [0, maxExclusive).</summary>
    public long NextLong(long maxExclusive)
    {
        if (maxExclusive <= 0)
            throw new ArgumentOutOfRangeException(nameof(maxExclusive));
        if (maxExclusive <= int.MaxValue)
            return NextInt((int)maxExclusive);

        ulong bound = (ulong)maxExclusive;
        ulong threshold = unchecked(0UL - bound) % bound;
        while (true)
        {
            ulong r = ((ulong)NextUInt32() << 32) | NextUInt32();
            if (r >= threshold)
                return (long)(r % bound);
        }
    }

    /// <summary>Uniform double in [0.0, 1.0).</summary>
    public double NextDouble() => NextUInt32() / 4294967296.0;

    /// <summary>Deterministic chance roll using integer basis points (0..10000).</summary>
    public bool RollBasisPoints(int chanceBasisPoints)
    {
        if (chanceBasisPoints <= 0) return false;
        if (chanceBasisPoints >= 10000) return true;
        return NextInt(10000) < chanceBasisPoints;
    }

    /// <summary>Deterministic chance roll from [0.0, 1.0] quantized to basis points (scale 10000).</summary>
    public bool RollChance(double chance0To1)
    {
        if (chance0To1 <= 0.0) return false;
        if (chance0To1 >= 1.0) return true;
        int threshold = (int)Math.Round(chance0To1 * 10000.0, MidpointRounding.AwayFromZero);
        return NextInt(10000) < threshold;
    }

    /// <summary>Picks an index proportional to positive weights, or -1 if total weight &lt;= 0.</summary>
    public int PickWeightedIndex(IReadOnlyList<long> weights)
    {
        long total = 0;
        for (int i = 0; i < weights.Count; i++)
        {
            if (weights[i] > 0) total += weights[i];
        }
        if (total <= 0) return -1;

        long roll = NextLong(total);
        long acc = 0;
        for (int i = 0; i < weights.Count; i++)
        {
            if (weights[i] <= 0) continue;
            acc += weights[i];
            if (roll < acc) return i;
        }
        return weights.Count - 1;
    }

    /// <summary>Draws up to k items without replacement weighted by positive weights.</summary>
    public List<T> DrawWeightedWithoutReplacement<T>(IReadOnlyList<T> items, IReadOnlyList<long> weights, int k)
    {
        if (items.Count != weights.Count)
            throw new ArgumentException("Items and weights must have equal length.");

        var result = new List<T>(Math.Min(Math.Max(0, k), items.Count));
        if (k <= 0 || items.Count == 0) return result;

        var remItems = new List<T>(items);
        var remWeights = new List<long>(weights);
        for (int draw = 0; draw < k && remItems.Count > 0; draw++)
        {
            int idx = PickWeightedIndex(remWeights);
            if (idx < 0) break;
            result.Add(remItems[idx]);
            remItems.RemoveAt(idx);
            remWeights.RemoveAt(idx);
        }
        return result;
    }

    /// <summary>Deterministic in-place Fisher-Yates shuffle.</summary>
    public void Shuffle<T>(IList<T> list)
    {
        for (int i = list.Count - 1; i > 0; i--)
        {
            int j = NextInt(i + 1);
            (list[i], list[j]) = (list[j], list[i]);
        }
    }
}
