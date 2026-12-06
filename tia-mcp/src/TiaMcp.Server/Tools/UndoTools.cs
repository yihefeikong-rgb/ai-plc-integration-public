using TiaMcp.Contracts;
using TiaMcp.Server.Safety;

namespace TiaMcp.Server.Tools
{
    public sealed class UndoTools
    {
        private readonly GuardedWritePipeline _pipeline;

        public UndoTools(GuardedWritePipeline pipeline)
        {
            _pipeline = pipeline;
        }

        public UndoResult Undo(string? projectPath, string? snapshotId)
        {
            return _pipeline.Undo(projectPath ?? string.Empty, snapshotId);
        }
    }
}
