using System.Text.Json.Nodes;
using Studio.SimCore.Determinism;
using Studio.SimCore.Persistence;
using Studio.SimCore.Random;
using Studio.SimCore.Time;
using Studio.SimCore.Tuning;
using Xunit;

namespace Studio.SimCore.Tests;

public sealed class SimCoreTests
{
    [Fact]
    public void RngStreamSet_IsDeterministic_AndStreamsAreIsolated()
    {
        var a = new RngStreamSet(4242);
        var b = new RngStreamSet(4242);

        // Advance 'loot' heavily on 'a' only
        for (int i = 0; i < 100; i++) a.GetStream("loot").NextInt(1000);

        // 'combat' stream must produce identical sequences regardless of 'loot' draws
        for (int i = 0; i < 25; i++)
        {
            Assert.Equal(a.GetStream("combat").NextInt(10000), b.GetStream("combat").NextInt(10000));
        }

        // Snapshot restore reproduces exact subsequent sequence
        var snap = a.ExportStates();
        var restored = new RngStreamSet(4242);
        restored.RestoreStates(snap);
        Assert.Equal(a.GetStream("loot").NextUInt32(), restored.GetStream("loot").NextUInt32());
        Assert.Equal(a.GetStream("combat").NextUInt32(), restored.GetStream("combat").NextUInt32());
    }

    [Fact]
    public void Pcg32_WeightedDrawAndShuffle_AreDeterministic()
    {
        var r1 = new Pcg32(99, 1);
        var r2 = new Pcg32(99, 1);
        var items = new[] { "a", "b", "c", "d" };
        var weights = new long[] { 10, 50, 30, 10 };

        var d1 = r1.DrawWeightedWithoutReplacement(items, weights, 3);
        var d2 = r2.DrawWeightedWithoutReplacement(items, weights, 3);
        Assert.Equal(d1, d2);
        Assert.Equal(3, d1.Distinct().Count());

        var list1 = new List<int> { 1, 2, 3, 4, 5, 6 };
        var list2 = new List<int> { 1, 2, 3, 4, 5, 6 };
        r1.Shuffle(list1);
        r2.Shuffle(list2);
        Assert.Equal(list1, list2);
    }

    [Fact]
    public void StateHashBuilder_AndFixedPoint_AreStable()
    {
        var h1 = new StateHashBuilder();
        h1.MixInt32(10);
        h1.MixDouble(-0.00000001, 4); // normalizes to +0.0
        h1.MixStableId(new StableId("hero_01"));

        var h2 = new StateHashBuilder();
        h2.MixInt32(10);
        h2.MixDouble(0.0, 4);
        h2.MixStableId(new StableId("hero_01"));

        Assert.Equal(h1.Value, h2.Value);
        Assert.Equal(2, FixedPoint100.DivideRoundHalfUp(3, 2));
        Assert.Equal(-2, FixedPoint100.DivideRoundHalfUp(-3, 2));
        Assert.Equal("1.5", FixedPoint100.Format(150));
        Assert.Equal(15, BasisPoints.ApplyTruncate(100, 1500));
    }

    [Fact]
    public void ClockCoordinator_FreezesSimulationWithoutStoppingPresentation()
    {
        var clock = new ClockCoordinator(fixedTickHz: 60.0);
        int ticks = clock.Advance(0.10);
        Assert.Equal(6, ticks);
        Assert.Equal(6, clock.SimulationTick);

        clock.SetMode(ClockMode.TacticalFreeze);
        int frozenTicks = clock.Advance(0.50);
        Assert.Equal(0, frozenTicks);
        Assert.Equal(6, clock.SimulationTick);
        Assert.True(clock.ChallengeTimeSeconds >= 0.59);
        Assert.True(clock.PresentationTimeSeconds >= 0.59);

        clock.SetMode(ClockMode.Paused);
        double challengeBefore = clock.ChallengeTimeSeconds;
        clock.Advance(0.25);
        Assert.Equal(challengeBefore, clock.ChallengeTimeSeconds);
        Assert.True(clock.PresentationTimeSeconds >= 0.84);
    }

    [Fact]
    public void TuningRegistry_SupportsBoundaries_AndAtomicPresetImport()
    {
        var reg = new TuningRegistry();
        reg.Register(new TuningParameter<float>("player.speed", "Speed", "", 5f, 1f, 15f, TuningApplyBoundary.Live, "Player"));
        reg.Register(new TuningParameter<int>("world.seed", "Seed", "", 100, 1, 9999, TuningApplyBoundary.NewSession, "World"));

        Assert.True(reg.StageValue("player.speed", 8f).IsValid);
        Assert.Equal(8f, reg.GetEffective("player.speed", 0f));

        Assert.True(reg.StageValue("world.seed", 555).IsValid);
        Assert.Equal(100, reg.GetEffective("world.seed", 0)); // not applied yet
        Assert.Equal(1, reg.ApplyBoundary(TuningApplyBoundary.NewSession));
        Assert.Equal(555, reg.GetEffective("world.seed", 0));

        string exported = reg.ExportPreset("test", "desc");

        // Atomic import fails completely if any entry is out of range
        string badJson = """{"preset_id":"bad","schema_version":1,"description":"","overrides":{"player.speed":12.0,"world.seed":999999}}""";
        Assert.False(reg.ImportPreset(badJson).IsValid);
        Assert.Equal(8f, reg.GetEffective("player.speed", 0f));

        reg.ResetAllToDefault();
        Assert.True(reg.ImportPreset(exported).IsValid);
        Assert.Equal(8f, reg.GetEffective("player.speed", 0f));
    }

    private sealed class TestSave
    {
        public int SchemaVersion { get; set; } = 2;
        public string HeroName { get; set; } = "Ada";
        public int Gold { get; set; } = 10;
    }

    private sealed class V1ToV2Migrator : IJsonSchemaMigrator
    {
        public int SourceVersion => 1;
        public int TargetVersion => 2;
        public JsonNode Migrate(JsonNode rootNode)
        {
            rootNode["Gold"] = (rootNode["Coins"]?.GetValue<int>() ?? 0) * 2;
            return rootNode;
        }
    }

    [Fact]
    public void VersionedSaveStore_HandlesCrash_BackupRecovery_AndMigration()
    {
        string tempDir = Path.Combine(Path.GetTempPath(), "StudioSimCoreTests_" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tempDir);
        try
        {
            string savePath = Path.Combine(tempDir, "slot1.json");
            var storage = new FileAtomicStorage();
            var migrations = new JsonMigrationPipeline();
            migrations.Register(new V1ToV2Migrator());

            var store = new VersionedSaveStore<TestSave>(
                savePath,
                currentSchemaVersion: 2,
                storage: storage,
                migrations: migrations,
                validator: s => s.Gold < 0 ? new[] { "Gold cannot be negative." } : Array.Empty<string>());

            // Save v1 -> v2 normal round trip + backup creation
            Assert.True(store.SaveAtomic(new TestSave { Gold = 50 }).Succeeded);
            Assert.True(store.SaveAtomic(new TestSave { Gold = 75 }).Succeeded);
            Assert.True(File.Exists(savePath + ".bak"));

            // Simulated crash before atomic commit keeps previous valid save intact
            storage.OnBeforeAtomicCommit = _ => throw new IOException("Simulated power loss");
            Assert.False(store.SaveAtomic(new TestSave { Gold = 999 }).Succeeded);
            storage.OnBeforeAtomicCommit = null;

            var afterCrash = store.Load();
            Assert.Equal(SaveLoadStatus.Loaded, afterCrash.Status);
            Assert.Equal(75, afterCrash.Payload!.Gold);

            // Corrupt main save -> surfaces MainCorruptBackupAvailable with valid backup payload (50)
            File.WriteAllText(savePath, "{corrupt json");
            var fallback = store.Load();
            Assert.Equal(SaveLoadStatus.MainCorruptBackupAvailable, fallback.Status);
            Assert.Equal(50, fallback.Payload!.Gold);

            // Schema migration from v1 -> v2
            File.WriteAllText(savePath, """{"SchemaVersion":1,"HeroName":"Ada","Coins":21}""");
            var migrated = store.Load();
            Assert.Equal(SaveLoadStatus.Loaded, migrated.Status);
            Assert.Equal(1, migrated.AppliedMigrations);
            Assert.Equal(42, migrated.Payload!.Gold);

            // Future schema rejected
            File.WriteAllText(savePath, """{"SchemaVersion":99,"HeroName":"Ada","Gold":10}""");
            var future = store.Load();
            Assert.Equal(SaveLoadStatus.UnsupportedVersion, future.Status);
        }
        finally
        {
            Directory.Delete(tempDir, recursive: true);
        }
    }
}
