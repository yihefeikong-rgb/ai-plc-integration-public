using System.Collections.Generic;
using TiaMcp.Contracts;

namespace TiaMcp.Server.Openness
{
    public sealed class BlockSourceRecord
    {
        public bool Exists { get; set; }
        public string BlockName { get; set; } = string.Empty;
        public string Format { get; set; } = "scl";
        public string Source { get; set; } = string.Empty;
        public string ProgrammingLanguage { get; set; } = "SCL";
        public bool IsFailSafe { get; set; }
    }

    /// <summary>
    /// TIA Portal V21 工程态会话抽象（严格限定工程操作，严禁包含 PLC Run/Stop 或运行态 IO 写入）。
    /// </summary>
    public interface ITiaSession
    {
        ProjectInspectResult InspectProject(string projectPath, bool readOnlyMode);
        List<BlockSummary> ListBlocks(string projectPath);
        BlockSourceRecord ReadBlockSource(string projectPath, string blockName);
        List<TagInfo> ReadTags(string projectPath, string? tableName = null);
        List<UdtInfo> ReadUdts(string projectPath);
        List<string> ReadWatchTables(string projectPath);
        List<string> ReadCrossReferences(string projectPath, string? symbolName = null);
        CompileReport Compile(string projectPath);
        void WriteBlock(string projectPath, string blockName, string format, string content);
        void DeleteBlock(string projectPath, string blockName);
        void UpsertTag(string projectPath, TagWriteRequest request);
        void DeleteTag(string projectPath, string tableName, string tagName);
        SaveOrArchiveResult SaveOrArchive(string projectPath, string action, string? archiveDir = null);
    }
}
