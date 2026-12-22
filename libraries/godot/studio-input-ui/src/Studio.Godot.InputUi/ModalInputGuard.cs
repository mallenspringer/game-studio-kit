using Godot;

namespace Studio.Godot.InputUi;

/// <summary>
/// Prevents same-frame input bleed when dismissing modal dialogs (e.g., pressing Confirm/Cancel
/// to close a popup will not simultaneously fire an action on the underlying gameplay screen).
/// </summary>
public sealed class ModalInputGuard
{
    private int _openModalCount;
    private ulong _lastClosedFrame = ulong.MaxValue;

    public bool IsBlockingUnderlyingInput =>
        _openModalCount > 0 || Engine.GetProcessFrames() == _lastClosedFrame;

    public void NotifyModalOpened() => _openModalCount++;

    public void NotifyModalClosed()
    {
        if (_openModalCount > 0) _openModalCount--;
        _lastClosedFrame = Engine.GetProcessFrames();
    }

    public void Reset()
    {
        _openModalCount = 0;
        _lastClosedFrame = ulong.MaxValue;
    }
}
