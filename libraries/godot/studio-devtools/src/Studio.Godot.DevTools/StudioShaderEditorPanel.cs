using System.Text.Json;
using Godot;

namespace Studio.Godot.DevTools;

public enum ShaderParamKind
{
    Float = 0,
    Color = 1
}

public sealed record ShaderParamDescriptor(
    string UniformName,
    string DisplayName,
    ShaderParamKind Kind,
    float MinValue = 0.0f,
    float MaxValue = 1.0f,
    float Step = 0.01f,
    Variant DefaultValue = default);

public sealed record RegisteredShaderEntry(
    string ShaderId,
    string DisplayName,
    ShaderMaterial Material,
    IReadOnlyList<ShaderParamDescriptor> Parameters);

/// <summary>
/// Embeddable live GUI editor for Godot ShaderMaterial float and color uniforms with JSON preset save/load.
/// </summary>
public partial class StudioShaderEditorPanel : PanelContainer
{
    private readonly List<RegisteredShaderEntry> _entries = new();
    private OptionButton? _shaderSelector;
    private VBoxContainer? _controlsContainer;
    private Label? _statusLabel;

    public string PresetDirectory { get; set; } = "user://shader-presets";

    public override void _Ready()
    {
        CustomMinimumSize = new Vector2(320, 320);

        var root = new VBoxContainer();
        root.AddThemeConstantOverride("separation", 6);
        AddChild(root);

        var header = new HBoxContainer();
        root.AddChild(header);

        var title = new Label
        {
            Text = "Shader Uniforms",
            SizeFlagsHorizontal = SizeFlags.ExpandFill
        };
        header.AddChild(title);

        _shaderSelector = new OptionButton();
        _shaderSelector.ItemSelected += _ => RebuildControlsForSelected();
        root.AddChild(_shaderSelector);

        var scroll = new ScrollContainer
        {
            SizeFlagsVertical = SizeFlags.ExpandFill,
            CustomMinimumSize = new Vector2(280, 180)
        };
        root.AddChild(scroll);

        _controlsContainer = new VBoxContainer { SizeFlagsHorizontal = SizeFlags.ExpandFill };
        _controlsContainer.AddThemeConstantOverride("separation", 6);
        scroll.AddChild(_controlsContainer);

        var actions = new HBoxContainer();
        actions.AddThemeConstantOverride("separation", 6);
        root.AddChild(actions);

        var resetBtn = new Button { Text = "Reset Defaults" };
        resetBtn.Pressed += ResetSelectedToDefaults;
        actions.AddChild(resetBtn);

        var saveBtn = new Button { Text = "Save Preset" };
        saveBtn.Pressed += SaveSelectedPreset;
        actions.AddChild(saveBtn);

        var loadBtn = new Button { Text = "Load Preset" };
        loadBtn.Pressed += LoadSelectedPreset;
        actions.AddChild(loadBtn);

        _statusLabel = new Label
        {
            Text = "No shaders registered.",
            AutowrapMode = TextServer.AutowrapMode.WordSmart
        };
        root.AddChild(_statusLabel);

        RebuildSelector();
    }

    public void RegisterShader(RegisteredShaderEntry entry)
    {
        ArgumentNullException.ThrowIfNull(entry);
        _entries.RemoveAll(e => string.Equals(e.ShaderId, entry.ShaderId, StringComparison.Ordinal));
        _entries.Add(entry);
        RebuildSelector();
    }

    public void ClearShaders()
    {
        _entries.Clear();
        RebuildSelector();
    }

    private RegisteredShaderEntry? SelectedEntry =>
        _shaderSelector is not null && _shaderSelector.Selected >= 0 && _shaderSelector.Selected < _entries.Count
            ? _entries[_shaderSelector.Selected]
            : null;

    private void RebuildSelector()
    {
        if (_shaderSelector is null) return;
        _shaderSelector.Clear();
        foreach (var entry in _entries)
        {
            _shaderSelector.AddItem(entry.DisplayName);
        }

        if (_entries.Count > 0)
        {
            _shaderSelector.Select(0);
            SetStatus($"Loaded {_entries.Count} shader(s).");
        }
        else
        {
            SetStatus("No shaders registered.");
        }

        RebuildControlsForSelected();
    }

    private void RebuildControlsForSelected()
    {
        if (_controlsContainer is null) return;
        foreach (Node child in _controlsContainer.GetChildren())
        {
            child.QueueFree();
        }

        var entry = SelectedEntry;
        if (entry is null) return;

        foreach (var param in entry.Parameters)
        {
            if (param.Kind == ShaderParamKind.Float)
            {
                BuildFloatControl(entry.Material, param);
            }
            else if (param.Kind == ShaderParamKind.Color)
            {
                BuildColorControl(entry.Material, param);
            }
        }
    }

    private void BuildFloatControl(ShaderMaterial material, ShaderParamDescriptor param)
    {
        var row = new VBoxContainer();
        row.AddThemeConstantOverride("separation", 2);
        _controlsContainer!.AddChild(row);

        Variant currentVar = material.GetShaderParameter(param.UniformName);
        float initial = currentVar.VariantType is Variant.Type.Float or Variant.Type.Int
            ? currentVar.AsSingle()
            : param.DefaultValue.AsSingle();

        var top = new HBoxContainer();
        row.AddChild(top);
        var label = new Label { Text = param.DisplayName, SizeFlagsHorizontal = SizeFlags.ExpandFill };
        var valueLabel = new Label { Text = $"{initial:0.###}" };
        top.AddChild(label);
        top.AddChild(valueLabel);

        var slider = new HSlider
        {
            MinValue = param.MinValue,
            MaxValue = param.MaxValue,
            Step = param.Step,
            Value = initial,
            Scrollable = false
        };
        slider.ValueChanged += v =>
        {
            float fv = (float)v;
            material.SetShaderParameter(param.UniformName, fv);
            valueLabel.Text = $"{fv:0.###}";
        };
        row.AddChild(slider);
    }

    private void BuildColorControl(ShaderMaterial material, ShaderParamDescriptor param)
    {
        var row = new HBoxContainer();
        _controlsContainer!.AddChild(row);

        Variant currentVar = material.GetShaderParameter(param.UniformName);
        Color initial = currentVar.VariantType == Variant.Type.Color
            ? currentVar.AsColor()
            : param.DefaultValue.AsColor();

        var label = new Label { Text = param.DisplayName, SizeFlagsHorizontal = SizeFlags.ExpandFill };
        var picker = new ColorPickerButton { Color = initial, CustomMinimumSize = new Vector2(72, 26) };
        picker.ColorChanged += c => material.SetShaderParameter(param.UniformName, c);
        row.AddChild(label);
        row.AddChild(picker);
    }

    private void ResetSelectedToDefaults()
    {
        var entry = SelectedEntry;
        if (entry is null) return;
        foreach (var param in entry.Parameters)
        {
            entry.Material.SetShaderParameter(param.UniformName, param.DefaultValue);
        }
        RebuildControlsForSelected();
        SetStatus($"Reset '{entry.DisplayName}' to defaults.");
    }

    private void SaveSelectedPreset()
    {
        var entry = SelectedEntry;
        if (entry is null) return;
        try
        {
            var data = new Dictionary<string, string>(StringComparer.Ordinal);
            foreach (var p in entry.Parameters)
            {
                Variant v = entry.Material.GetShaderParameter(p.UniformName);
                data[p.UniformName] = p.Kind == ShaderParamKind.Color
                    ? v.AsColor().ToHtml(includeAlpha: true)
                    : v.AsSingle().ToString("G9", System.Globalization.CultureInfo.InvariantCulture);
            }

            string dir = ProjectSettings.GlobalizePath(PresetDirectory);
            Directory.CreateDirectory(dir);
            string path = Path.Combine(dir, $"{entry.ShaderId}.json");
            File.WriteAllText(path, JsonSerializer.Serialize(data, new JsonSerializerOptions { WriteIndented = true }));
            SetStatus($"Saved preset to {path}");
        }
        catch (Exception ex)
        {
            SetStatus($"Save failed: {ex.Message}");
        }
    }

    private void LoadSelectedPreset()
    {
        var entry = SelectedEntry;
        if (entry is null) return;
        try
        {
            string path = Path.Combine(ProjectSettings.GlobalizePath(PresetDirectory), $"{entry.ShaderId}.json");
            if (!File.Exists(path))
            {
                SetStatus($"No preset found at {path}");
                return;
            }

            var data = JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(path));
            if (data is null) return;

            foreach (var p in entry.Parameters)
            {
                if (!data.TryGetValue(p.UniformName, out var raw)) continue;
                if (p.Kind == ShaderParamKind.Color)
                {
                    entry.Material.SetShaderParameter(p.UniformName, Color.FromHtml(raw));
                }
                else if (float.TryParse(raw, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out float fv))
                {
                    entry.Material.SetShaderParameter(p.UniformName, fv);
                }
            }

            RebuildControlsForSelected();
            SetStatus($"Loaded preset for '{entry.DisplayName}'.");
        }
        catch (Exception ex)
        {
            SetStatus($"Load failed: {ex.Message}");
        }
    }

    private void SetStatus(string text)
    {
        if (_statusLabel is not null) _statusLabel.Text = text;
    }
}
