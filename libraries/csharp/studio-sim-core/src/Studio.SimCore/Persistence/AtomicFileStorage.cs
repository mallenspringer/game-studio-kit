using System.Text;

namespace Studio.SimCore.Persistence;

public interface IAtomicStorage
{
    void WriteAtomic(string targetPath, string content, string? backupPath = null);
    string ReadAllText(string targetPath);
    bool Exists(string targetPath);
    void Delete(string targetPath);
}

/// <summary>
/// Cross-platform atomic file storage using WriteThrough + Flush(flushToDisk: true)
/// to a sibling .tmp file followed by atomic rename/replace with optional .bak preservation.
/// Includes an OnBeforeAtomicCommit test seam for deterministic crash-recovery tests.
/// </summary>
public sealed class FileAtomicStorage : IAtomicStorage
{
    /// <summary>Optional hook invoked after temp flush and before atomic rename/replace.</summary>
    public Action<string>? OnBeforeAtomicCommit { get; set; }

    public void WriteAtomic(string targetPath, string content, string? backupPath = null)
    {
        if (string.IsNullOrWhiteSpace(targetPath))
            throw new ArgumentException("Target path cannot be null or whitespace.", nameof(targetPath));

        string fullTarget = Path.GetFullPath(targetPath);
        string? directory = Path.GetDirectoryName(fullTarget);
        if (!string.IsNullOrEmpty(directory))
        {
            Directory.CreateDirectory(directory);
        }

        string tempPath = fullTarget + ".tmp";
        try
        {
            using (var stream = new FileStream(tempPath, FileMode.Create, FileAccess.Write, FileShare.None, 4096, FileOptions.WriteThrough))
            using (var writer = new StreamWriter(stream, new UTF8Encoding(encoderShouldEmitUTF8Identifier: false)))
            {
                writer.Write(content);
                writer.Flush();
                stream.Flush(flushToDisk: true);
            }

            OnBeforeAtomicCommit?.Invoke(tempPath);

            if (!string.IsNullOrWhiteSpace(backupPath) && File.Exists(fullTarget))
            {
                string fullBackup = Path.GetFullPath(backupPath);
                File.Replace(tempPath, fullTarget, fullBackup, ignoreMetadataErrors: true);
            }
            else
            {
                File.Move(tempPath, fullTarget, overwrite: true);
            }
        }
        catch
        {
            try { if (File.Exists(tempPath)) File.Delete(tempPath); } catch { /* ignore cleanup error */ }
            throw;
        }
    }

    public string ReadAllText(string targetPath)
    {
        if (string.IsNullOrWhiteSpace(targetPath))
            throw new ArgumentException("Target path cannot be null or whitespace.", nameof(targetPath));
        return File.ReadAllText(Path.GetFullPath(targetPath), Encoding.UTF8);
    }

    public bool Exists(string targetPath) =>
        !string.IsNullOrWhiteSpace(targetPath) && File.Exists(Path.GetFullPath(targetPath));

    public void Delete(string targetPath)
    {
        if (string.IsNullOrWhiteSpace(targetPath)) return;
        string full = Path.GetFullPath(targetPath);
        if (File.Exists(full)) File.Delete(full);
    }
}

/// <summary>
/// In-memory atomic storage for fast unit tests and crash-injection simulation.
/// </summary>
public sealed class InMemoryAtomicStorage : IAtomicStorage
{
    private readonly Dictionary<string, string> _files = new(StringComparer.Ordinal);

    public Action<string>? OnBeforeAtomicCommit { get; set; }

    public void WriteAtomic(string targetPath, string content, string? backupPath = null)
    {
        OnBeforeAtomicCommit?.Invoke(targetPath + ".tmp");

        if (!string.IsNullOrWhiteSpace(backupPath) && _files.TryGetValue(targetPath, out var existing))
        {
            _files[backupPath] = existing;
        }

        _files[targetPath] = content;
    }

    public string ReadAllText(string targetPath) =>
        _files.TryGetValue(targetPath, out var content)
            ? content
            : throw new FileNotFoundException($"Virtual file not found: '{targetPath}'");

    public bool Exists(string targetPath) => _files.ContainsKey(targetPath);

    public void Delete(string targetPath) => _files.Remove(targetPath);
}
