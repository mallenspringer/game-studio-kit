using System.Text.Json;
using System.Text.Json.Nodes;

namespace Studio.SimCore.Persistence;

public enum SaveLoadStatus
{
    Loaded,
    NotFound,
    MainCorruptBackupAvailable,
    UnsupportedVersion,
    BothCorrupt,
    InvalidData
}

public sealed record SaveWriteResult(bool Succeeded, string? ErrorMessage = null);

public sealed record SaveLoadResult<T>(
    SaveLoadStatus Status,
    T? Payload,
    int AppliedMigrations = 0,
    string? Message = null);

/// <summary>
/// Crash-safe, versioned JSON save store with automatic .bak fallback and schema migration support.
/// </summary>
public sealed class VersionedSaveStore<T> where T : class
{
    private readonly string _mainPath;
    private readonly string _backupPath;
    private readonly int _currentSchemaVersion;
    private readonly IAtomicStorage _storage;
    private readonly JsonMigrationPipeline _migrations;
    private readonly Func<T, IReadOnlyList<string>>? _validator;
    private readonly JsonSerializerOptions _jsonOptions;

    public VersionedSaveStore(
        string mainPath,
        int currentSchemaVersion,
        IAtomicStorage? storage = null,
        JsonMigrationPipeline? migrations = null,
        Func<T, IReadOnlyList<string>>? validator = null,
        JsonSerializerOptions? jsonOptions = null)
    {
        if (string.IsNullOrWhiteSpace(mainPath))
            throw new ArgumentException("Main path cannot be empty.", nameof(mainPath));

        _mainPath = mainPath;
        _backupPath = mainPath + ".bak";
        _currentSchemaVersion = currentSchemaVersion;
        _storage = storage ?? new FileAtomicStorage();
        _migrations = migrations ?? new JsonMigrationPipeline();
        _validator = validator;
        _jsonOptions = jsonOptions ?? new JsonSerializerOptions { WriteIndented = true };
    }

    public SaveWriteResult SaveAtomic(T payload)
    {
        try
        {
            if (_validator is not null)
            {
                var errs = _validator(payload);
                if (errs.Count > 0)
                    return new SaveWriteResult(false, "Validation failed: " + string.Join("; ", errs));
            }

            string json = JsonSerializer.Serialize(payload, _jsonOptions);
            // Round-trip parse verification before touching existing save or backup.
            if (JsonSerializer.Deserialize<T>(json, _jsonOptions) is null)
                return new SaveWriteResult(false, "Serialized save failed round-trip verification.");

            _storage.WriteAtomic(_mainPath, json, _backupPath);
            return new SaveWriteResult(true);
        }
        catch (Exception ex)
        {
            return new SaveWriteResult(false, ex.Message);
        }
    }

    public SaveLoadResult<T> Load()
    {
        bool mainExists = _storage.Exists(_mainPath);
        bool backupExists = _storage.Exists(_backupPath);

        if (!mainExists && !backupExists)
            return new SaveLoadResult<T>(SaveLoadStatus.NotFound, null, 0, "No save file found.");

        if (mainExists)
        {
            var mainResult = TryLoadSingle(_mainPath);
            if (mainResult.Status is SaveLoadStatus.Loaded or SaveLoadStatus.UnsupportedVersion)
                return mainResult;

            if (backupExists)
            {
                var bakResult = TryLoadSingle(_backupPath);
                if (bakResult.Status == SaveLoadStatus.Loaded)
                {
                    return new SaveLoadResult<T>(
                        SaveLoadStatus.MainCorruptBackupAvailable,
                        bakResult.Payload,
                        bakResult.AppliedMigrations,
                        $"Main save is invalid ({mainResult.Message}); valid backup available.");
                }
            }

            return new SaveLoadResult<T>(
                backupExists ? SaveLoadStatus.BothCorrupt : mainResult.Status,
                null,
                0,
                mainResult.Message);
        }

        var onlyBackup = TryLoadSingle(_backupPath);
        return onlyBackup.Status == SaveLoadStatus.Loaded
            ? new SaveLoadResult<T>(SaveLoadStatus.MainCorruptBackupAvailable, onlyBackup.Payload, onlyBackup.AppliedMigrations, "Main save missing; valid backup available.")
            : new SaveLoadResult<T>(SaveLoadStatus.BothCorrupt, null, 0, onlyBackup.Message);
    }

    public SaveLoadResult<T> LoadBackup()
    {
        if (!_storage.Exists(_backupPath))
            return new SaveLoadResult<T>(SaveLoadStatus.NotFound, null, 0, "No backup save found.");
        return TryLoadSingle(_backupPath);
    }

    private SaveLoadResult<T> TryLoadSingle(string path)
    {
        try
        {
            string raw = _storage.ReadAllText(path);
            var rootNode = JsonNode.Parse(raw);
            if (rootNode is null)
                return new SaveLoadResult<T>(SaveLoadStatus.InvalidData, null, 0, "Save JSON parsed to null.");

            rootNode = _migrations.Migrate(rootNode, _currentSchemaVersion, out int applied);
            var payload = rootNode.Deserialize<T>(_jsonOptions);
            if (payload is null)
                return new SaveLoadResult<T>(SaveLoadStatus.InvalidData, null, applied, "Save deserialized to null.");

            if (_validator is not null)
            {
                var errs = _validator(payload);
                if (errs.Count > 0)
                    return new SaveLoadResult<T>(SaveLoadStatus.InvalidData, null, applied, string.Join("; ", errs));
            }

            return new SaveLoadResult<T>(SaveLoadStatus.Loaded, payload, applied);
        }
        catch (UnsupportedSchemaVersionException ex)
        {
            return new SaveLoadResult<T>(SaveLoadStatus.UnsupportedVersion, null, 0, ex.Message);
        }
        catch (Exception ex)
        {
            return new SaveLoadResult<T>(SaveLoadStatus.InvalidData, null, 0, ex.Message);
        }
    }
}
