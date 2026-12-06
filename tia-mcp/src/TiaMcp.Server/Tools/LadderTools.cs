using TiaMcp.CartGen;

namespace TiaMcp.Server.Tools
{
    public sealed class LadderTools
    {
        public CartGenResult GenerateXml(string ladderSpecJson)
        {
            return SimaticMlGenerator.GenerateFromJson(ladderSpecJson);
        }
    }
}
