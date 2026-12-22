using System.Text;
using Godot;
using Studio.SimCore.Tuning;
using File = System.IO.File;

namespace Studio.Godot.DevTools;

/// <summary>
/// Drop-in Godot 4.7 C# Autoload providing:
/// 1) F10 slide-out Developer Drawer (searchable TuningRegistry editor, live ShaderUniforms tab, LLM Log Handoff tab)
/// 2) Backtick (`) drop-down Dev Console with custom command routing and playtest note capture
/// 3) OS.AddLogger ring buffer with credential redaction and one-click "Export / Copy for an LLM" Markdown report
/// 4) IsCapturingTextInput guard so gameplay shortcuts never fire while editing drawer/console fields.
/// </summary>
public partial class StudioDevTools : CanvasLayer
{
    public static StudioDevTools? Instance { get; private set; }

    public string ProjectDisplayName { get; set; } = "Game";
    public string ReportOutputPath { get; set; } = "res://dev-reports/latest.md";
    public string TuningPresetPath { get; set; } = "res://content/dev_tuning_defaults.json";

    public StudioDevLog Logs { get; } = new();
    public StudioShaderEditorPanel ShaderPanel { get; private set; } = null!;

    private readonly Dictionary<string, Func<string[], string>> _commands = new(StringComparer.OrdinalIgnoreCase);
    private readonly List<string> _playtestNotes = new();

    private ITuningRegistry? _tuningRegistry;
    private Func<string>? _customContextProvider;

    private PanelContainer _drawer = null!;
    private PanelContainer _console = null!;
    private LineEdit _searchBox = null!;
    private OptionButton _domainFilter = null!;
    private VBoxContainer _tuningList = null!;
    private Label _tuningStatus = null!;
    private Label _handoffStatus = null!;
    private RichTextLabel _handoffLogView = null!;
    private RichTextLabel _consoleLogView = null!;
    private LineEdit _commandInput = null!;

    private long _lastRenderedLogRevision = -1;
    private double _logPollAccum;

    /// <summary>
    /// True whenever the dev console or drawer currently owns keyboard focus on a text/numeric field.
    /// Gameplay controllers should check this before handling WASD/hotkey input.
    /// </summary>
    public bool IsCapturingTextInput
    {
        get
        {
            if ((!_drawer.Visible && !_console.Visible) || !IsInsideTree()) return false;
            var owner = GetViewport()?.GuiGetFocusOwner();
            return owner is LineEdit or TextEdit or SpinBox;
        }
    }

    public bool IsAnyOverlayOpen => (_drawer?.Visible ?? false) || (_console?.Visible ?? false);

    public override void _Ready()
    {
        Instance = this;
        Layer = 90;
        OS.AddLogger(Logs);

        var root = new Control { MouseFilter = Control.MouseFilterEnum.Ignore };
        AddChild(root);
        root.SetAnchorsAndOffsetsPreset(Control.LayoutPreset.FullRect);

        BuildDrawer(root);
        BuildConsole(root);
        _drawer.Hide();
        _console.Hide();

        RegisterBuiltInCommands();
        Logs.Add("dev", $"{ProjectDisplayName} StudioDevTools ready · Godot {Engine.GetVersionInfo()["string"]}");
    }

    public override void _ExitTree()
    {
        OS.RemoveLogger(Logs);
        if (Instance == this) Instance = null;
    }

    public override void _UnhandledKeyInput(InputEvent @event)
    {
        if (@event is not InputEventKey { Pressed: true, Echo: false } key) return;

        if (key.Keycode == Key.F10)
        {
            SetDrawerVisible(!_drawer.Visible);
            GetViewport().SetInputAsHandled();
        }
        else if (key.Keycode == Key.Quoteleft)
        {
            SetConsoleVisible(!_console.Visible);
            GetViewport().SetInputAsHandled();
        }
    }

    public override void _Process(double delta)
    {
        if (!IsAnyOverlayOpen) return;
        _logPollAccum += delta;
        if (_logPollAccum < 0.2) return;
        _logPollAccum = 0;

        long rev = Logs.Revision;
        if (rev != _lastRenderedLogRevision)
        {
            _lastRenderedLogRevision = rev;
            string joined = string.Join("\n", Logs.Snapshot());
            _consoleLogView.Text = joined;
            _handoffLogView.Text = joined;
        }
    }

    /// <summary>Binds a Studio.SimCore ITuningRegistry to the slide-out Tuning tab.</summary>
    public void BindTuningRegistry(ITuningRegistry registry)
    {
        _tuningRegistry = registry;
        RebuildDomainDropdown();
        RebuildTuningList();
    }

    /// <summary>Registers an optional callback returning game-specific runtime state for LLM diagnostic reports.</summary>
    public void SetContextProvider(Func<string>? provider) => _customContextProvider = provider;

    /// <summary>Registers a slash/console command runnable from the backtick console.</summary>
    public void RegisterCommand(string name, Func<string[], string> handler)
    {
        if (!string.IsNullOrWhiteSpace(name))
        {
            _commands[name.Trim()] = handler;
        }
    }

    /// <summary>Records a timestamped playtest observation included in exported diagnostic reports.</summary>
    public void LogPlaytestNote(string note)
    {
        if (string.IsNullOrWhiteSpace(note)) return;
        string entry = $"{DateTimeOffset.UtcNow:HH:mm:ss}Z · {note.Trim()}";
        _playtestNotes.Add(entry);
        Logs.Add("note", note.Trim());
    }

    public void SetDrawerVisible(bool visible)
    {
        _drawer.Visible = visible;
        if (visible) RebuildTuningList();
    }

    public void SetConsoleVisible(bool visible)
    {
        _console.Visible = visible;
        if (visible)
        {
            _commandInput.CallDeferred(Control.MethodName.GrabFocus);
        }
    }

    public string BuildLlmReport()
    {
        var sb = new StringBuilder();
        sb.AppendLine($"# {ProjectDisplayName} Development Report");
        sb.AppendLine();
        sb.AppendLine($"Exported (UTC): {DateTimeOffset.UtcNow:O}");
        sb.AppendLine();
        sb.AppendLine("## Runtime Context");
        sb.AppendLine($"- Scene: {GetTree().CurrentScene?.SceneFilePath ?? "(none)"}");
        sb.AppendLine($"- Godot: {Engine.GetVersionInfo()["string"]} ({OS.GetName()})");
        sb.AppendLine($"- Renderer: {RenderingServer.GetCurrentRenderingMethod()} · {RenderingServer.GetVideoAdapterName()}");
        sb.AppendLine($"- Viewport: {GetViewport().GetVisibleRect().Size} · {Engine.GetFramesPerSecond():F1} FPS");

        if (_customContextProvider is not null)
        {
            try
            {
                string extra = _customContextProvider();
                if (!string.IsNullOrWhiteSpace(extra))
                {
                    sb.AppendLine();
                    sb.AppendLine("### Game Context");
                    sb.AppendLine(extra.TrimEnd());
                }
            }
            catch (Exception ex)
            {
                sb.AppendLine($"- Custom context provider threw: {ex.Message}");
            }
        }

        if (_playtestNotes.Count > 0)
        {
            sb.AppendLine();
            sb.AppendLine("## Playtest Notes");
            foreach (var note in _playtestNotes)
            {
                sb.AppendLine($"- {note}");
            }
        }

        if (_tuningRegistry is not null)
        {
            string overridesJson = _tuningRegistry.ExportPreset("active", "Active non-default overrides", onlyModified: true);
            sb.AppendLine();
            sb.AppendLine("## Active Tuning Overrides");
            sb.AppendLine("```json");
            sb.AppendLine(overridesJson);
            sb.AppendLine("```");
        }

        sb.AppendLine();
        sb.AppendLine("## Recent Logs");
        sb.AppendLine("```text");
        foreach (string line in Logs.Snapshot())
        {
            sb.AppendLine(line.Replace("\r", string.Empty));
        }
        sb.AppendLine("```");
        return sb.ToString();
    }

    public string ExportReportToDisk()
    {
        bool sourceAvailable = File.Exists(ProjectSettings.GlobalizePath("res://project.godot"));
        string path = ProjectSettings.GlobalizePath(sourceAvailable ? ReportOutputPath : "user://dev-reports/latest.md");
        string? dir = Path.GetDirectoryName(path);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        File.WriteAllText(path, BuildLlmReport(), Encoding.UTF8);

        if (DisplayServer.GetName() != "headless")
        {
            DisplayServer.ClipboardSet($"Please inspect the {ProjectDisplayName} development report at {path}");
        }

        SetHandoffStatus($"Saved report to {path} (handoff prompt copied to clipboard).");
        return path;
    }

    public void CopyReportToClipboard()
    {
        if (DisplayServer.GetName() != "headless")
        {
            DisplayServer.ClipboardSet(BuildLlmReport());
            SetHandoffStatus("Copied full Markdown diagnostic report to clipboard.");
        }
    }

    private void BuildDrawer(Control root)
    {
        _drawer = CreateOverlayPanel(root);
        _drawer.SetAnchorsAndOffsetsPreset(Control.LayoutPreset.RightWide);
        _drawer.OffsetLeft = -460;
        _drawer.OffsetTop = 16;
        _drawer.OffsetRight = -16;
        _drawer.OffsetBottom = -16;

        var vbox = new VBoxContainer();
        vbox.AddThemeConstantOverride("separation", 8);
        _drawer.AddChild(vbox);

        var header = new HBoxContainer();
        vbox.AddChild(header);
        var title = new Label { Text = "Studio Dev Drawer", SizeFlagsHorizontal = Control.SizeFlags.ExpandFill };
        header.AddChild(title);
        var closeBtn = new Button { Text = "Close (F10)" };
        closeBtn.Pressed += () => SetDrawerVisible(false);
        header.AddChild(closeBtn);

        var tabs = new TabContainer { SizeFlagsVertical = Control.SizeFlags.ExpandFill };
        vbox.AddChild(tabs);

        // Tab 1: Tuning
        var tuningTab = new VBoxContainer { Name = "Tuning" };
        tuningTab.AddThemeConstantOverride("separation", 6);
        tabs.AddChild(tuningTab);

        var filterRow = new HBoxContainer();
        filterRow.AddThemeConstantOverride("separation", 6);
        tuningTab.AddChild(filterRow);

        _domainFilter = new OptionButton();
        _domainFilter.ItemSelected += _ => RebuildTuningList();
        filterRow.AddChild(_domainFilter);

        _searchBox = new LineEdit { PlaceholderText = "Filter parameters...", SizeFlagsHorizontal = Control.SizeFlags.ExpandFill };
        _searchBox.TextChanged += _ => RebuildTuningList();
        filterRow.AddChild(_searchBox);

        var presetRow = new HBoxContainer();
        presetRow.AddThemeConstantOverride("separation", 6);
        tuningTab.AddChild(presetRow);

        var saveDefaults = new Button { Text = "Save Preset" };
        saveDefaults.Pressed += SaveTuningPreset;
        presetRow.AddChild(saveDefaults);

        var loadDefaults = new Button { Text = "Load Preset" };
        loadDefaults.Pressed += LoadTuningPreset;
        presetRow.AddChild(loadDefaults);

        var resetAll = new Button { Text = "Reset All" };
        resetAll.Pressed += () =>
        {
            _tuningRegistry?.ResetAllToDefault();
            RebuildTuningList();
            _tuningStatus.Text = "Reset all parameters to defaults.";
        };
        presetRow.AddChild(resetAll);

        var scroll = new ScrollContainer { SizeFlagsVertical = Control.SizeFlags.ExpandFill };
        tuningTab.AddChild(scroll);

        _tuningList = new VBoxContainer { SizeFlagsHorizontal = Control.SizeFlags.ExpandFill };
        _tuningList.AddThemeConstantOverride("separation", 6);
        scroll.AddChild(_tuningList);

        _tuningStatus = new Label { Text = "Bind an ITuningRegistry to inspect parameters.", AutowrapMode = TextServer.AutowrapMode.WordSmart };
        tuningTab.AddChild(_tuningStatus);

        // Tab 2: Shaders
        ShaderPanel = new StudioShaderEditorPanel { Name = "Shaders" };
        tabs.AddChild(ShaderPanel);

        // Tab 3: LLM Handoff
        var handoffTab = new VBoxContainer { Name = "LLM Handoff" };
        handoffTab.AddThemeConstantOverride("separation", 6);
        tabs.AddChild(handoffTab);

        var handoffBtns = new HBoxContainer();
        handoffBtns.AddThemeConstantOverride("separation", 6);
        handoffTab.AddChild(handoffBtns);

        var exportBtn = new Button { Text = "Export Report" };
        exportBtn.Pressed += () => ExportReportToDisk();
        handoffBtns.AddChild(exportBtn);

        var copyBtn = new Button { Text = "Copy for LLM" };
        copyBtn.Pressed += CopyReportToClipboard;
        handoffBtns.AddChild(copyBtn);

        var clearBtn = new Button { Text = "Clear Logs" };
        clearBtn.Pressed += () => { Logs.Clear(); _lastRenderedLogRevision = -1; };
        handoffBtns.AddChild(clearBtn);

        _handoffStatus = new Label { Text = "Exports scene context, tuning overrides, playtest notes, and redacted logs.", AutowrapMode = TextServer.AutowrapMode.WordSmart };
        handoffTab.AddChild(_handoffStatus);

        _handoffLogView = new RichTextLabel
        {
            SizeFlagsVertical = Control.SizeFlags.ExpandFill,
            ScrollFollowing = true,
            SelectionEnabled = true
        };
        handoffTab.AddChild(_handoffLogView);
    }

    private void BuildConsole(Control root)
    {
        _console = CreateOverlayPanel(root);
        _console.SetAnchorsAndOffsetsPreset(Control.LayoutPreset.BottomWide);
        _console.OffsetLeft = 16;
        _console.OffsetRight = -16;
        _console.OffsetTop = -340;
        _console.OffsetBottom = -16;

        var vbox = new VBoxContainer();
        vbox.AddThemeConstantOverride("separation", 6);
        _console.AddChild(vbox);

        var header = new HBoxContainer();
        header.AddThemeConstantOverride("separation", 6);
        vbox.AddChild(header);

        var title = new Label { Text = "Studio Dev Console", SizeFlagsHorizontal = Control.SizeFlags.ExpandFill };
        header.AddChild(title);

        var exportBtn = new Button { Text = "Export Report" };
        exportBtn.Pressed += () => ExportReportToDisk();
        header.AddChild(exportBtn);

        var closeBtn = new Button { Text = "Close (`)" };
        closeBtn.Pressed += () => SetConsoleVisible(false);
        header.AddChild(closeBtn);

        _consoleLogView = new RichTextLabel
        {
            SizeFlagsVertical = Control.SizeFlags.ExpandFill,
            ScrollFollowing = true,
            SelectionEnabled = true
        };
        vbox.AddChild(_consoleLogView);

        _commandInput = new LineEdit { PlaceholderText = "Type 'help', 'note <text>', or 'report'..." };
        _commandInput.TextSubmitted += ExecuteConsoleCommand;
        vbox.AddChild(_commandInput);
    }

    private static PanelContainer CreateOverlayPanel(Control parent)
    {
        var panel = new PanelContainer();
        var style = new StyleBoxFlat
        {
            BgColor = new Color(0.08f, 0.09f, 0.12f, 0.94f),
            BorderColor = new Color(0.32f, 0.48f, 0.72f, 0.90f),
            BorderWidthLeft = 2,
            BorderWidthTop = 2,
            BorderWidthRight = 2,
            BorderWidthBottom = 2,
            ContentMarginLeft = 10,
            ContentMarginTop = 8,
            ContentMarginRight = 10,
            ContentMarginBottom = 8
        };
        panel.AddThemeStyleboxOverride("panel", style);
        parent.AddChild(panel);
        return panel;
    }

    private void RebuildDomainDropdown()
    {
        _domainFilter.Clear();
        _domainFilter.AddItem("All");
        if (_tuningRegistry is null) return;
        foreach (string domain in _tuningRegistry.GetAllDomains())
        {
            _domainFilter.AddItem(domain);
        }
        _domainFilter.Select(0);
    }

    private void RebuildTuningList()
    {
        foreach (Node child in _tuningList.GetChildren())
        {
            child.QueueFree();
        }

        if (_tuningRegistry is null) return;

        string selectedDomain = _domainFilter.Selected > 0 ? _domainFilter.GetItemText(_domainFilter.Selected) : "All";
        string query = _searchBox.Text.Trim();

        var items = selectedDomain == "All" ? _tuningRegistry.GetAll() : _tuningRegistry.GetByDomain(selectedDomain);
        int shown = 0;

        foreach (var param in items)
        {
            if (query.Length > 0
                && !param.Key.Contains(query, StringComparison.OrdinalIgnoreCase)
                && !param.Label.Contains(query, StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }

            shown++;
            AddTuningRow(param);
        }

        _tuningStatus.Text = $"Showing {shown} parameter(s).";
    }

    private void AddTuningRow(ITuningParameter param)
    {
        var box = new VBoxContainer();
        box.AddThemeConstantOverride("separation", 2);
        _tuningList.AddChild(box);

        var top = new HBoxContainer();
        box.AddChild(top);

        string badge = param.ApplyBoundary == TuningApplyBoundary.Live ? "[Live]" : $"[{param.ApplyBoundary}]";
        var label = new Label
        {
            Text = $"{param.Label} {badge}",
            TooltipText = $"{param.Key}: {param.Description}",
            SizeFlagsHorizontal = Control.SizeFlags.ExpandFill
        };
        top.AddChild(label);

        var reset = new Button { Text = "↺", TooltipText = "Reset to default" };
        reset.Pressed += () =>
        {
            param.ResetToDefault();
            RebuildTuningList();
        };
        top.AddChild(reset);

        if (param.ValueType == typeof(float) || param.ValueType == typeof(double) || param.ValueType == typeof(int))
        {
            var spin = new SpinBox
            {
                MinValue = Convert.ToDouble(param.RawMinValue),
                MaxValue = Convert.ToDouble(param.RawMaxValue),
                Step = param.ValueType == typeof(int) ? 1.0 : 0.05,
                Value = Convert.ToDouble(param.RawStagedValue),
                Suffix = string.IsNullOrEmpty(param.Units) ? "" : " " + param.Units
            };
            spin.ValueChanged += v =>
            {
                object boxed = param.ValueType == typeof(int) ? (int)Math.Round(v)
                    : param.ValueType == typeof(float) ? (float)v : v;
                var res = _tuningRegistry!.StageValue(param.Key, boxed);
                _tuningStatus.Text = res.IsValid
                    ? $"{param.Key} = {param.RawStagedValue} ({param.ApplyBoundary})"
                    : res.ErrorMessage ?? "Invalid value.";
            };
            box.AddChild(spin);
        }
        else if (param.ValueType == typeof(bool))
        {
            var check = new CheckBox { ButtonPressed = (bool)param.RawStagedValue, Text = param.Key };
            check.Toggled += on => _tuningRegistry!.StageValue(param.Key, on);
            box.AddChild(check);
        }
    }

    private void SaveTuningPreset()
    {
        if (_tuningRegistry is null) return;
        try
        {
            string path = ProjectSettings.GlobalizePath(TuningPresetPath);
            string? dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(path, _tuningRegistry.ExportPreset("dev-defaults", "Saved from StudioDevTools"), Encoding.UTF8);
            _tuningStatus.Text = $"Saved tuning preset to {path}";
        }
        catch (Exception ex)
        {
            _tuningStatus.Text = $"Save failed: {ex.Message}";
        }
    }

    private void LoadTuningPreset()
    {
        if (_tuningRegistry is null) return;
        try
        {
            string path = ProjectSettings.GlobalizePath(TuningPresetPath);
            if (!File.Exists(path))
            {
                _tuningStatus.Text = $"No preset found at {path}";
                return;
            }
            var res = _tuningRegistry.ImportPreset(File.ReadAllText(path, Encoding.UTF8));
            RebuildTuningList();
            _tuningStatus.Text = res.IsValid ? $"Loaded preset from {path}" : (res.ErrorMessage ?? "Import failed.");
        }
        catch (Exception ex)
        {
            _tuningStatus.Text = $"Load failed: {ex.Message}";
        }
    }

    private void RegisterBuiltInCommands()
    {
        RegisterCommand("help", _ => "Commands: " + string.Join(", ", _commands.Keys.OrderBy(k => k)));
        RegisterCommand("clear", _ => { Logs.Clear(); _lastRenderedLogRevision = -1; return "Logs cleared."; });
        RegisterCommand("report", _ => $"Saved report to {ExportReportToDisk()}");
        RegisterCommand("note", args =>
        {
            string text = string.Join(" ", args);
            if (string.IsNullOrWhiteSpace(text)) return "Usage: note <observation>";
            LogPlaytestNote(text);
            return "Playtest note recorded.";
        });
    }

    private void ExecuteConsoleCommand(string raw)
    {
        _commandInput.Clear();
        string trimmed = raw.Trim();
        if (trimmed.Length == 0) return;

        Logs.Add("cmd", $"> {trimmed}");
        string[] parts = trimmed.Split(' ', StringSplitOptions.RemoveEmptyEntries);
        string cmd = parts[0];
        string[] args = parts.Length > 1 ? parts[1..] : Array.Empty<string>();

        if (_commands.TryGetValue(cmd, out var handler))
        {
            try
            {
                string output = handler(args);
                if (!string.IsNullOrWhiteSpace(output)) Logs.Add("dev", output);
            }
            catch (Exception ex)
            {
                Logs.Add("error", $"Command '{cmd}' threw: {ex.Message}");
            }
        }
        else
        {
            Logs.Add("warning", $"Unknown command '{cmd}'. Type 'help'.");
        }
    }

    private void SetHandoffStatus(string msg) => _handoffStatus.Text = msg;
}
