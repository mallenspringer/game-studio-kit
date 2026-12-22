using System.Text.Json.Nodes;

namespace Studio.SimCore.Persistence;

public sealed class UnsupportedSchemaVersionException : Exception
{
    public int FoundVersion { get; }
    public int SupportedVersion { get; }

    public UnsupportedSchemaVersionException(int foundVersion, int supportedVersion)
        : base($"Schema version {foundVersion} is unsupported (current supported version: {supportedVersion}).")
    {
        FoundVersion = foundVersion;
        SupportedVersion = supportedVersion;
    }
}

public interface IJsonSchemaMigrator
{
    int SourceVersion { get; }
    int TargetVersion { get; }
    JsonNode Migrate(JsonNode rootNode);
}

/// <summary>
/// Sequential JSON schema migration pipeline (vN -> vN+1) rejecting future/unsupported versions.
/// </summary>
public sealed class JsonMigrationPipeline
{
    private readonly List<IJsonSchemaMigrator> _migrators = new();
    private readonly string _versionPropertyName;

    public JsonMigrationPipeline(string versionPropertyName = "SchemaVersion")
    {
        _versionPropertyName = versionPropertyName;
    }

    public void Register(IJsonSchemaMigrator migrator)
    {
        ArgumentNullException.ThrowIfNull(migrator);
        if (migrator.TargetVersion <= migrator.SourceVersion)
            throw new ArgumentException("TargetVersion must be strictly greater than SourceVersion.");
        _migrators.Add(migrator);
    }

    public JsonNode Migrate(JsonNode rootNode, int targetVersion, out int appliedCount)
    {
        ArgumentNullException.ThrowIfNull(rootNode);
        appliedCount = 0;

        int current = rootNode[_versionPropertyName]?.GetValue<int>()
                      ?? rootNode["schemaVersion"]?.GetValue<int>()
                      ?? rootNode["schema_version"]?.GetValue<int>()
                      ?? 0;

        if (current > targetVersion)
            throw new UnsupportedSchemaVersionException(current, targetVersion);

        while (current < targetVersion)
        {
            var migrator = _migrators.FirstOrDefault(m => m.SourceVersion == current);
            if (migrator is null)
                throw new UnsupportedSchemaVersionException(current, targetVersion);

            rootNode = migrator.Migrate(rootNode);
            current = migrator.TargetVersion;
            rootNode[_versionPropertyName] = current;
            appliedCount++;
        }

        return rootNode;
    }
}
