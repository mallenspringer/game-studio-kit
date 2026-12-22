namespace Studio.SimCore.Time;

public enum ClockMode
{
    /// <summary>World simulation ticks advance normally alongside presentation and challenge timers.</summary>
    Running,
    /// <summary>World simulation is frozen (e.g., tactical encounter or minigame), while challenge &amp; presentation clocks still advance.</summary>
    TacticalFreeze,
    /// <summary>Simulation and challenge clocks are paused (e.g., modal pause menu), while presentation clock still advances for UI polish.</summary>
    Paused
}

/// <summary>
/// Separates simulation, challenge, and presentation clocks so tactical encounters and menus
/// never require mutating global engine TimeScale (which breaks UI animations and shaders).
/// </summary>
public sealed class ClockCoordinator
{
    public double FixedTickIntervalSeconds { get; }
    public ClockMode Mode { get; private set; } = ClockMode.Running;
    public long SimulationTick { get; private set; }
    public double SimulationTimeSeconds { get; private set; }
    public double ChallengeTimeSeconds { get; private set; }
    public double PresentationTimeSeconds { get; private set; }

    private double _simAccumulator;

    public ClockCoordinator(double fixedTickHz = 60.0)
    {
        if (fixedTickHz <= 0.0)
            throw new ArgumentOutOfRangeException(nameof(fixedTickHz));
        FixedTickIntervalSeconds = 1.0 / fixedTickHz;
    }

    public void SetMode(ClockMode mode) => Mode = mode;

    /// <summary>
    /// Advances clocks by deltaSeconds and returns the number of fixed simulation ticks elapsed.
    /// </summary>
    public int Advance(double deltaSeconds)
    {
        if (deltaSeconds <= 0.0) return 0;

        PresentationTimeSeconds += deltaSeconds;

        if (Mode is ClockMode.Running or ClockMode.TacticalFreeze)
        {
            ChallengeTimeSeconds += deltaSeconds;
        }

        if (Mode != ClockMode.Running)
        {
            return 0;
        }

        SimulationTimeSeconds += deltaSeconds;
        _simAccumulator += deltaSeconds;

        int ticks = 0;
        while (_simAccumulator >= FixedTickIntervalSeconds - 1e-7)
        {
            SimulationTick++;
            ticks++;
            _simAccumulator -= FixedTickIntervalSeconds;
            if (_simAccumulator < 0.0) _simAccumulator = 0.0;
        }
        return ticks;
    }

    public void Restore(ClockMode mode, long simulationTick, double simulationTimeSeconds)
    {
        Mode = mode;
        SimulationTick = Math.Max(0, simulationTick);
        SimulationTimeSeconds = Math.Max(0.0, simulationTimeSeconds);
        _simAccumulator = 0.0;
    }
}
