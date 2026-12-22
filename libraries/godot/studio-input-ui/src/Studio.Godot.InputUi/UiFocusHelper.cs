using Godot;

namespace Studio.Godot.InputUi;

/// <summary>
/// QueueFree-safe keyboard/gamepad UI focus helpers, deferred focus acquisition,
/// ScrollContainer.FollowFocus wiring, and explicit focus-neighbor chain builders.
/// </summary>
public static class UiFocusHelper
{
    public static bool IsNodeAlive(Node? node) =>
        node is not null && GodotObject.IsInstanceValid(node) && !node.IsQueuedForDeletion();

    public static bool IsControlFocusable(Control? ctrl) =>
        IsNodeAlive(ctrl)
        && ctrl!.Visible
        && ctrl.FocusMode != Control.FocusModeEnum.None
        && (ctrl is not BaseButton btn || !btn.Disabled);

    public static void ConfigureScrollFollowFocus(Node root)
    {
        if (!IsNodeAlive(root)) return;
        if (root is ScrollContainer sc) sc.FollowFocus = true;

        foreach (Node child in root.GetChildren())
        {
            if (child.IsQueuedForDeletion()) continue;
            ConfigureScrollFollowFocus(child);
        }
    }

    public static Control? FindFirstFocusable(Node root)
    {
        if (!IsNodeAlive(root)) return null;
        if (root is Control ctrl)
        {
            if (!ctrl.Visible) return null;
            if (IsControlFocusable(ctrl)) return ctrl;
        }

        foreach (Node child in root.GetChildren())
        {
            if (child.IsQueuedForDeletion()) continue;
            if (child is Control childCtrl && !childCtrl.Visible) continue;
            var found = FindFirstFocusable(child);
            if (found is not null) return found;
        }

        return null;
    }

    public static void GrabFocusDeferred(Control? target, Node? fallbackRoot = null)
    {
        Callable.From(() =>
        {
            if (IsControlFocusable(target) && target!.IsInsideTree())
            {
                target.GrabFocus();
                return;
            }

            if (fallbackRoot is not null && IsNodeAlive(fallbackRoot))
            {
                var first = FindFirstFocusable(fallbackRoot);
                if (IsControlFocusable(first) && first!.IsInsideTree())
                {
                    first.GrabFocus();
                }
            }
        }).CallDeferred();
    }

    public static void GrabFirstFocusableDeferred(Node root)
    {
        if (!IsNodeAlive(root)) return;
        GrabFocusDeferred(null, root);
    }

    public static bool IsFocusInside(Node root)
    {
        if (!IsNodeAlive(root)) return false;
        Node? cur = root.GetViewport()?.GuiGetFocusOwner();
        if (cur is not Control focused || !IsControlFocusable(focused)) return false;

        while (cur is not null)
        {
            if (!IsNodeAlive(cur)) return false;
            if (cur is Control c && !c.Visible) return false;
            if (cur == root) return true;
            cur = cur.GetParent();
        }
        return false;
    }

    public static void WireVerticalList(
        IReadOnlyList<Control> rawItems,
        Control? topAnchor = null,
        Control? bottomAnchor = null)
    {
        var items = rawItems.Where(c => IsControlFocusable(c) && c.IsInsideTree()).ToList();
        if (items.Count == 0) return;

        for (int i = 0; i < items.Count; i++)
        {
            if (i > 0)
            {
                items[i].FocusNeighborTop = items[i].GetPathTo(items[i - 1]);
            }
            else if (IsControlFocusable(topAnchor) && topAnchor!.IsInsideTree())
            {
                items[0].FocusNeighborTop = items[0].GetPathTo(topAnchor);
                topAnchor.FocusNeighborBottom = topAnchor.GetPathTo(items[0]);
            }

            if (i + 1 < items.Count)
            {
                items[i].FocusNeighborBottom = items[i].GetPathTo(items[i + 1]);
            }
            else if (IsControlFocusable(bottomAnchor) && bottomAnchor!.IsInsideTree())
            {
                items[i].FocusNeighborBottom = items[i].GetPathTo(bottomAnchor);
            }
        }
    }

    public static void WireHorizontalRow(IReadOnlyList<Control> rawItems, bool wrap = false)
    {
        var items = rawItems.Where(c => IsControlFocusable(c) && c.IsInsideTree()).ToList();
        if (items.Count <= 1) return;

        for (int i = 0; i < items.Count; i++)
        {
            if (i > 0) items[i].FocusNeighborLeft = items[i].GetPathTo(items[i - 1]);
            else if (wrap) items[0].FocusNeighborLeft = items[0].GetPathTo(items[^1]);

            if (i + 1 < items.Count) items[i].FocusNeighborRight = items[i].GetPathTo(items[i + 1]);
            else if (wrap) items[^1].FocusNeighborRight = items[^1].GetPathTo(items[0]);
        }
    }

    public static void WireSideBySideColumns(
        IReadOnlyList<Control> rawLeft,
        IReadOnlyList<Control> rawRight,
        Control? topAnchor = null,
        Control? preferredLeftReturn = null,
        bool matchIndexAcrossColumns = false)
    {
        var left = rawLeft.Where(c => IsControlFocusable(c) && c.IsInsideTree()).ToList();
        var right = rawRight.Where(c => IsControlFocusable(c) && c.IsInsideTree()).ToList();

        WireVerticalList(left, topAnchor: topAnchor);
        WireVerticalList(right, topAnchor: topAnchor);

        if (left.Count == 0 || right.Count == 0) return;

        for (int i = 0; i < left.Count; i++)
        {
            var targetRight = matchIndexAcrossColumns ? right[Math.Min(i, right.Count - 1)] : right[0];
            if (left[i].FocusNeighborRight.IsEmpty)
            {
                left[i].FocusNeighborRight = left[i].GetPathTo(targetRight);
            }
        }

        Control fallbackLeft = (IsControlFocusable(preferredLeftReturn) && preferredLeftReturn!.IsInsideTree())
            ? preferredLeftReturn
            : left[0];

        for (int i = 0; i < right.Count; i++)
        {
            var targetLeft = matchIndexAcrossColumns ? left[Math.Min(i, left.Count - 1)] : fallbackLeft;
            if (right[i].FocusNeighborLeft.IsEmpty)
            {
                right[i].FocusNeighborLeft = right[i].GetPathTo(targetLeft);
            }
        }
    }
}
