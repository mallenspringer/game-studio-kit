using System.Globalization;

namespace Studio.SimCore.Determinism;

/// <summary>
/// Integer basis-point arithmetic (10000 = 100.00%) for cross-runtime determinism.
/// </summary>
public static class BasisPoints
{
    public const int OneHundredPercent = 10000;

    public static int ApplyTruncate(int value, int bps) => (int)(((long)value * bps) / OneHundredPercent);

    public static long ApplyTruncate(long value, int bps) => (value * bps) / OneHundredPercent;

    public static int ApplyRoundHalfUp(int value, int bps) =>
        FixedPoint100.DivideRoundHalfUp((long)value * bps, OneHundredPercent);
}

/// <summary>
/// Fixed-point centi-unit arithmetic (scale 100, e.g., 150 = 1.50) with symmetric round-half-up.
/// </summary>
public static class FixedPoint100
{
    public const int Scale = 100;

    public static int FromDouble(double value) =>
        (int)Math.Round(value * Scale, MidpointRounding.AwayFromZero);

    public static int DivideRoundHalfUp(long numerator, long denominator)
    {
        if (denominator <= 0)
            throw new ArgumentOutOfRangeException(nameof(denominator));
        if (numerator >= 0)
            return (int)((numerator + denominator / 2) / denominator);
        return -(int)(((-numerator) + denominator / 2) / denominator);
    }

    public static int ToIntRoundHalfUp(long scaledValue) => DivideRoundHalfUp(scaledValue, Scale);

    public static string Format(long scaledValue)
    {
        long whole = scaledValue / Scale;
        long frac = Math.Abs(scaledValue % Scale);
        if (frac == 0)
            return whole.ToString(CultureInfo.InvariantCulture);

        string sign = scaledValue < 0 && whole == 0 ? "-" : "";
        return frac % 10 == 0
            ? $"{sign}{whole}.{frac / 10}"
            : $"{sign}{whole}.{frac:D2}";
    }
}
