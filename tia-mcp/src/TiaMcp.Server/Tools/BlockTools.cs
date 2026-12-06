using System;
using TiaMcp.Contracts;
using TiaMcp.Server.Openness;
using TiaMcp.Server.Safety;

namespace TiaMcp.Server.Tools
{
    public sealed class BlockTools
    {
        private readonly ITiaSession _session;
        private readonly GuardedWritePipeline _pipeline;
        private readonly CliOptions _options;

        public BlockTools(ITiaSession session, GuardedWritePipeline pipeline, CliOptions options)
        {
            _session = session;
            _pipeline = pipeline;
            _options = options;
        }

        public PlcReadResult Read(string? projectPath, string kind, string? name = null)
        {
            var resolved = !string.IsNullOrWhiteSpace(projectPath)
                ? projectPath!.Trim()
                : (!string.IsNullOrWhiteSpace(_options.ProjectPath)
                    ? _options.ProjectPath!
                    : (_options.FakeSession ? CommandValidator.ApprovedProjectFileName : string.Empty));
            var (ok, err) = CommandValidator.ValidateProjectPath(resolved, _options.ProjectPath);
            if (!ok)
                throw new ArgumentException(err);

            var normKind = (kind ?? "blocks").Trim().ToLowerInvariant();
            switch (normKind)
            {
                case "blocks":
                    return new PlcReadResult
                    {
                        Kind = "blocks",
                        Blocks = _session.ListBlocks(resolved),
                    };
                case "block_source":
                    if (string.IsNullOrWhiteSpace(name))
                        throw new ArgumentException("读取 block_source 必须提供 name");
                    var rec = _session.ReadBlockSource(resolved, name!.Trim());
                    return new PlcReadResult
                    {
                        Kind = "block_source",
                        Source = rec.Exists ? rec.Source : null,
                        ContentHash = rec.Exists ? OptimisticLockGuard.ComputeContentHash(rec.Source) : null,
                    };
                case "tags":
                    return new PlcReadResult
                    {
                        Kind = "tags",
                        Tags = _session.ReadTags(resolved, name),
                    };
                case "udts":
                    return new PlcReadResult
                    {
                        Kind = "udts",
                        Udts = _session.ReadUdts(resolved),
                    };
                case "watch_tables":
                    return new PlcReadResult
                    {
                        Kind = "watch_tables",
                        WatchTables = _session.ReadWatchTables(resolved),
                    };
                case "cross_references":
                    return new PlcReadResult
                    {
                        Kind = "cross_references",
                        CrossReferences = _session.ReadCrossReferences(resolved, name),
                    };
                default:
                    throw new ArgumentException(
                        $"不支持的读取类型: {kind}（允许 blocks / block_source / tags / udts / watch_tables / cross_references）"
                    );
            }
        }

        public BlockWriteResult WriteBlock(BlockWriteRequest request) => _pipeline.WriteBlock(request);

        public Ob1WireResult WireOb1(Ob1WireRequest request) => _pipeline.WireFbToOb1(request);
    }
}
