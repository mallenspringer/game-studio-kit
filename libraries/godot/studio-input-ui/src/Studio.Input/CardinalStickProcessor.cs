namespace Studio.Input;

public enum CardinalDirection
{
    North,
    South,
    East,
    West
}

public readonly record struct StickStepResult(CardinalDirection? ActiveDirection, bool StepTriggered);

/// <summary>
/// Converts raw 2D analog stick axes into crisp 4-way grid/menu steps using:
/// 1) Radial engage/release Schmitt-trigger hysteresis,
/// 2) Bowtie 4-way cardinal angular cones (45-degree diagonal dead-band rejection),
/// 3) Short thumb-travel settle window on initial deflection / axis turn,
/// 4) Post-release opposite-axis physical spring-snapback lockout (85ms), and
/// 5) Delayed Auto-Shift (DAS) repeat timing.
/// </summary>
public sealed class CardinalStickProcessor
{
    public const double SettleWindowSec = 0.028;
    public const double AxisSwitchSettleSec = 0.055;
    public const double SnapbackLockoutSec = 0.085;
    public const double DasInitialDelaySec = 0.24;
    public const double DasRepeatIntervalSec = 0.13;

    private CardinalDirection? _committedDir;
    private CardinalDirection? _candidateDir;
    private double _candidateTimer;
    private double _repeatTimer;
    private CardinalDirection? _lastReleasedDir;
    private double _snapbackTimer;

    public void Reset()
    {
        _committedDir = null;
        _candidateDir = null;
        _candidateTimer = 0;
        _repeatTimer = 0;
        _lastReleasedDir = null;
        _snapbackTimer = 0;
    }

    public StickStepResult Update(
        float rawX,
        float rawY,
        double deltaSec,
        float userDeadzone,
        StickMode mode)
    {
        if (_snapbackTimer > 0)
        {
            _snapbackTimer = Math.Max(0, _snapbackTimer - deltaSec);
            if (_snapbackTimer <= 0)
            {
                _lastReleasedDir = null;
            }
        }

        if (mode == StickMode.DpadOnly)
        {
            Reset();
            return new StickStepResult(null, false);
        }

        float minEngage = mode == StickMode.Gated4Way ? 0.46f : 0.36f;
        float engageRadius = Math.Clamp(Math.Max(userDeadzone, minEngage), 0.15f, 0.80f);
        float releaseRadius = engageRadius * 0.62f;

        float mag = MathF.Sqrt(rawX * rawX + rawY * rawY);
        float threshold = _committedDir.HasValue ? releaseRadius : engageRadius;

        if (mag < threshold)
        {
            if (_committedDir.HasValue)
            {
                _lastReleasedDir = _committedDir;
                _snapbackTimer = SnapbackLockoutSec;
            }
            _committedDir = null;
            _candidateDir = null;
            _candidateTimer = 0;
            _repeatTimer = 0;
            return new StickStepResult(null, false);
        }

        var classified = ClassifyCardinal(rawX, rawY, mode, _committedDir);
        if (!classified.HasValue)
        {
            _candidateDir = null;
            _candidateTimer = 0;
            return new StickStepResult(_committedDir, false);
        }

        var desired = classified.Value;

        if (!_committedDir.HasValue
            && _lastReleasedDir.HasValue
            && _snapbackTimer > 0
            && IsOpposite(desired, _lastReleasedDir.Value)
            && mag < 0.82f)
        {
            return new StickStepResult(null, false);
        }

        if (_committedDir == desired)
        {
            _candidateDir = null;
            _candidateTimer = 0;
            _repeatTimer -= deltaSec;
            if (_repeatTimer <= 0)
            {
                _repeatTimer = DasRepeatIntervalSec;
                return new StickStepResult(_committedDir, true);
            }
            return new StickStepResult(_committedDir, false);
        }

        double neededSettle = _committedDir.HasValue ? AxisSwitchSettleSec : SettleWindowSec;
        if (_candidateDir != desired)
        {
            _candidateDir = desired;
            _candidateTimer = deltaSec;
        }
        else
        {
            _candidateTimer += deltaSec;
        }

        if (_candidateTimer >= neededSettle)
        {
            _committedDir = desired;
            _candidateDir = null;
            _candidateTimer = 0;
            _repeatTimer = DasInitialDelaySec;
            return new StickStepResult(_committedDir, true);
        }

        return new StickStepResult(_committedDir, false);
    }

    private static CardinalDirection? ClassifyCardinal(float x, float y, StickMode mode, CardinalDirection? currentCommitted)
    {
        float absX = MathF.Abs(x);
        float absY = MathF.Abs(y);
        float enterRatio = mode == StickMode.Gated4Way ? 1.73f : 1.28f;
        float holdRatio = mode == StickMode.Gated4Way ? 1.22f : 1.05f;

        CardinalDirection dominant = absX >= absY
            ? (x < 0f ? CardinalDirection.West : CardinalDirection.East)
            : (y < 0f ? CardinalDirection.North : CardinalDirection.South);

        float major = MathF.Max(absX, absY);
        float minor = MathF.Min(absX, absY);
        float requiredRatio = (currentCommitted.HasValue && currentCommitted.Value == dominant)
            ? holdRatio
            : enterRatio;

        return major < minor * requiredRatio ? null : dominant;
    }

    private static bool IsOpposite(CardinalDirection a, CardinalDirection b) =>
        (a == CardinalDirection.North && b == CardinalDirection.South)
        || (a == CardinalDirection.South && b == CardinalDirection.North)
        || (a == CardinalDirection.East && b == CardinalDirection.West)
        || (a == CardinalDirection.West && b == CardinalDirection.East);
}
