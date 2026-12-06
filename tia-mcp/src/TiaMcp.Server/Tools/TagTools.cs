using TiaMcp.Contracts;
using TiaMcp.Server.Safety;

namespace TiaMcp.Server.Tools
{
    public sealed class TagTools
    {
        private readonly GuardedWritePipeline _pipeline;

        public TagTools(GuardedWritePipeline pipeline)
        {
            _pipeline = pipeline;
        }

        public TagWriteResult WriteTag(TagWriteRequest request) => _pipeline.WriteTag(request);
    }
}
