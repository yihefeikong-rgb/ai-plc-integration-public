using System;
using System.Collections.Generic;
using System.Linq;
using TiaMcp.Contracts;
using TiaMcp.Server.Openness;

namespace TiaMcp.Tests
{
    /// <summary>
    /// 离线内存 TIA 会话桩（供零 TIA 环境单元测试与编译自动回滚验证）。
    /// </summary>
    public sealed class FakeTiaSession : ITiaSession
    {
        public Dictionary<string, BlockSourceRecord> Blocks { get; } =
            new Dictionary<string, BlockSourceRecord>(StringComparer.OrdinalIgnoreCase);

        public List<TagInfo> Tags { get; } = new List<TagInfo>();
        public List<UdtInfo> Udts { get; } = new List<UdtInfo>();
        public List<string> WatchTables { get; } = new List<string> { "Watch table_1" };
        public int WriteBlockCalls { get; private set; }
        public int DeleteBlockCalls { get; private set; }
        public int UpsertTagCalls { get; private set; }
        public int DeleteTagCalls { get; private set; }

        public ProjectInspectResult InspectProject(string projectPath, bool readOnlyMode) =>
            new ProjectInspectResult
            {
                Connected = true,
                ProjectName = "demo_V21",
                ProjectPath = projectPath,
                TiaVersion = "V21",
                ReadOnlyMode = readOnlyMode,
                Devices = new List<DeviceInfo>
                {
                    new DeviceInfo
                    {
                        Name = CommandValidator.ApprovedDeviceName,
                        TypeIdentifier = "System:Device.S71500",
                        Rack = 0,
                        Slot = 1,
                        HasPlcSoftware = true,
                    }
                },
            };

        public List<BlockSummary> ListBlocks(string projectPath) =>
            Blocks.Values.Select((b, idx) => new BlockSummary
            {
                Name = b.BlockName,
                Number = 100 + idx,
                BlockType = "FB",
                ProgrammingLanguage = b.ProgrammingLanguage,
                IsFailSafe = b.IsFailSafe,
            }).ToList();

        public BlockSourceRecord ReadBlockSource(string projectPath, string blockName)
        {
            if (Blocks.TryGetValue(blockName, out var existing))
            {
                return new BlockSourceRecord
                {
                    Exists = true,
                    BlockName = existing.BlockName,
                    Format = existing.Format,
                    Source = existing.Source,
                    ProgrammingLanguage = existing.ProgrammingLanguage,
                    IsFailSafe = existing.IsFailSafe,
                };
            }
            return new BlockSourceRecord { Exists = false, BlockName = blockName };
        }

        public List<TagInfo> ReadTags(string projectPath, string? tableName = null) =>
            Tags.Where(t => string.IsNullOrWhiteSpace(tableName) ||
                            string.Equals(t.TableName, tableName, StringComparison.OrdinalIgnoreCase))
                .ToList();

        public List<UdtInfo> ReadUdts(string projectPath) => new List<UdtInfo>(Udts);
        public List<string> ReadWatchTables(string projectPath) => new List<string>(WatchTables);
        public List<string> ReadCrossReferences(string projectPath, string? symbolName = null) =>
            Blocks.Keys
                .Where(k => string.IsNullOrWhiteSpace(symbolName) || k.IndexOf(symbolName!, StringComparison.OrdinalIgnoreCase) >= 0)
                .ToList();

        public CompileReport Compile(string projectPath)
        {
            var errors = new List<CompileMessage>();
            foreach (var block in Blocks.Values)
            {
                if (block.Source.Contains("SYNTAX_ERROR"))
                {
                    errors.Add(new CompileMessage
                    {
                        Severity = "Error",
                        Path = block.BlockName,
                        Description = "Simulated SCL syntax error",
                        Line = 1,
                    });
                }
            }
            return new CompileReport
            {
                Success = errors.Count == 0,
                State = errors.Count == 0 ? "Success" : "Error",
                ErrorCount = errors.Count,
                WarningCount = 0,
                Messages = errors,
            };
        }

        public void WriteBlock(string projectPath, string blockName, string format, string content)
        {
            WriteBlockCalls++;
            Blocks[blockName] = new BlockSourceRecord
            {
                Exists = true,
                BlockName = blockName,
                Format = format,
                Source = content,
                ProgrammingLanguage = format == "xml" ? "LAD" : "SCL",
                IsFailSafe = false,
            };
        }

        public void DeleteBlock(string projectPath, string blockName)
        {
            DeleteBlockCalls++;
            Blocks.Remove(blockName);
        }

        public void UpsertTag(string projectPath, TagWriteRequest request)
        {
            UpsertTagCalls++;
            Tags.RemoveAll(t => string.Equals(t.Name, request.TagName, StringComparison.OrdinalIgnoreCase));
            Tags.Add(new TagInfo
            {
                TableName = request.TableName,
                Name = request.TagName,
                DataType = request.DataType,
                LogicalAddress = request.LogicalAddress,
                Comment = request.Comment,
            });
        }

        public void DeleteTag(string projectPath, string tableName, string tagName)
        {
            DeleteTagCalls++;
            Tags.RemoveAll(t =>
                string.Equals(t.TableName, tableName, StringComparison.OrdinalIgnoreCase) &&
                string.Equals(t.Name, tagName, StringComparison.OrdinalIgnoreCase));
        }

        public SaveOrArchiveResult SaveOrArchive(string projectPath, string action, string? archiveDir = null) =>
            new SaveOrArchiveResult
            {
                Ok = true,
                Action = action,
                ArchivePath = string.Equals(action, "archive", StringComparison.OrdinalIgnoreCase)
                    ? "demo_V21_backup.zap21"
                    : null,
            };
    }
}
