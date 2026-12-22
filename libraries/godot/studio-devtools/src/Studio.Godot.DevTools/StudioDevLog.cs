using System.Text.RegularExpressions;
using Godot;

namespace Studio.Godot.DevTools;

/// <summary>
/// Thread-safe Godot Logger ring buffer with timeout-protected credential redaction.
/// Attach via OS.AddLogger() in _Ready() and detach via OS.RemoveLogger() in _ExitTree().
/// </summary>
public partial class StudioDevLog : Logger
{
    private const int DefaultCapacity = 350;
    private const int MaxEntryChars = 6000;

    private static readonly Regex CredentialsRegex = new(
        @"(?i)(\b(?:api[-_ ]?key|token|secret|password|authorization)\s*[=:]\s*(?:bearer\s+)?[""']?)[^\s&,""'}]+",
        RegexOptions.CultureInvariant,
        TimeSpan.FromMilliseconds(100));

    private readonly Queue<string> _buffer = new();
    private readonly List<string> _extraSecrets = new();
    private readonly object _gate = new();
    private readonly int _capacity;
    private long _revision;

    public StudioDevLog(int capacity = DefaultCapacity)
    {
        _capacity = Math.Max(32, capacity);
    }

    /// <summary>Registers an exact secret string (e.g., from an environment variable) for redaction.</summary>
    public void RegisterSecret(string? secretValue)
    {
        if (string.IsNullOrWhiteSpace(secretValue)) return;
        lock (_gate)
        {
            if (!_extraSecrets.Contains(secretValue, StringComparer.Ordinal))
            {
                _extraSecrets.Add(secretValue);
            }
        }
    }

    public override void _LogMessage(string message, bool error) =>
        Add(error ? "stderr" : "info", message);

    public override void _LogError(
        string function,
        string file,
        int line,
        string code,
        string rationale,
        bool editorNotify,
        int errorType,
        global::Godot.Collections.Array<ScriptBacktrace> scriptBacktraces)
    {
        string detail = string.IsNullOrWhiteSpace(rationale) ? code : $"{rationale} ({code})";
        Add(((ErrorType)errorType).ToString().ToLowerInvariant(), $"{detail}\n  {file}:{line} {function}");
    }

    public void Add(string level, string message)
    {
        lock (_gate)
        {
            string cleaned = message.TrimEnd();
            if (cleaned.Length == 0) return;

            for (int i = 0; i < _extraSecrets.Count; i++)
            {
                cleaned = cleaned.Replace(_extraSecrets[i], "[redacted]", StringComparison.Ordinal);
            }

            if (cleaned.Length > MaxEntryChars)
            {
                cleaned = cleaned[..MaxEntryChars] + " ...[truncated]";
            }

            try
            {
                cleaned = CredentialsRegex.Replace(cleaned, "$1[redacted]");
            }
            catch (RegexMatchTimeoutException)
            {
                cleaned = "[entry omitted during credential filtering]";
            }

            while (_buffer.Count >= _capacity)
            {
                _buffer.Dequeue();
            }

            _buffer.Enqueue($"{DateTimeOffset.UtcNow:HH:mm:ss.fff}Z [{level}] {cleaned}");
            _revision++;
        }
    }

    public long Revision
    {
        get { lock (_gate) return _revision; }
    }

    public string[] Snapshot()
    {
        lock (_gate) return _buffer.ToArray();
    }

    public void Clear()
    {
        lock (_gate)
        {
            _buffer.Clear();
            _revision++;
        }
    }
}
