using System;
using TiaMcp.Contracts;
using TiaMcp.Server.Safety;

namespace TiaMcp.Server.Tools
{
    public sealed class UndoTools
    {
        private readonly GuardedWritePipeline _pipeline;
        private readonly SnapshotManager _snapshots;

        public UndoTools(GuardedWritePipeline pipeline, SnapshotManager snapshots)
        {
            _pipeline = pipeline ?? throw new ArgumentNullException(nameof(pipeline));
            _snapshots = snapshots ?? throw new ArgumentNullException(nameof(snapshots));
        }

        public UndoResult Undo(string? projectPath, string? snapshotId)
        {
            return _pipeline.Undo(projectPath ?? string.Empty, snapshotId);
        }

        public SnapshotListResult ListSnapshots(int limit = 20, bool includeUndone = false)
        {
            return _snapshots.ListSnapshots(limit, includeUndone);
        }
    }
}
