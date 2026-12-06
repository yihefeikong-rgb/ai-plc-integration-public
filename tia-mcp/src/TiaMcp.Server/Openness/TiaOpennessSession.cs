using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using TiaMcp.Contracts;

#if HAS_TIA_OPENNESS
using Siemens.Engineering;
using Siemens.Engineering.Compiler;
using Siemens.Engineering.HW;
using Siemens.Engineering.HW.Features;
using Siemens.Engineering.SW;
using Siemens.Engineering.SW.Blocks;
using Siemens.Engineering.SW.ExternalSources;
using Siemens.Engineering.SW.Tags;
#endif

namespace TiaMcp.Server.Openness
{
    /// <summary>
    /// 真实 TIA Portal V21 Openness 会话实现（仅工程态操作，绝对不含 PLC Run/Stop/实时 IO）。
    /// </summary>
    public sealed class TiaOpennessSession : ITiaSession
    {
        private readonly string _deviceName;
        private readonly bool _allowHeadless;

        internal static Encoding BlockSourceEncoding { get; } = new UTF8Encoding(false);

        public TiaOpennessSession(
            string deviceName = CommandValidator.ApprovedDeviceName,
            bool allowHeadless = false)
        {
            _deviceName = string.IsNullOrWhiteSpace(deviceName)
                ? CommandValidator.ApprovedDeviceName
                : deviceName;
            _allowHeadless = allowHeadless;
        }

        internal static void WriteBlockPayloadFile(string filePath, string content)
        {
            // TIA Portal V21 外部源严格要求 UTF-8 无 BOM
            File.WriteAllText(filePath, content, BlockSourceEncoding);
        }

        internal static InvalidOperationException CreateMissingTiaProcessException() =>
            new InvalidOperationException(
                "未检测到运行中的 TIA Portal V21 进程，请先打开 TIA Portal V21 工程（或显式传入 --allow-headless 以允许无界面冷启动）。"
            );

#if HAS_TIA_OPENNESS
        private TiaPortal AttachOrCreate()
        {
            var processes = TiaPortal.GetProcesses();
            if (processes != null && processes.Count > 0)
            {
                return processes[0].Attach();
            }
            if (!_allowHeadless)
            {
                throw CreateMissingTiaProcessException();
            }
            return new TiaPortal(TiaPortalMode.WithoutUserInterface);
        }

        private static Project GetOrOpenProject(TiaPortal tia, string projectPath)
        {
            var norm = Path.GetFullPath(projectPath);
            foreach (var open in tia.Projects)
            {
                if (open.Path != null &&
                    string.Equals(Path.GetFullPath(open.Path.FullName), norm, StringComparison.OrdinalIgnoreCase))
                {
                    return open;
                }
            }
            return tia.Projects.Open(new FileInfo(norm));
        }

        private PlcSoftware ResolvePlcSoftware(Project project)
        {
            foreach (var device in project.Devices)
            {
                if (!string.IsNullOrWhiteSpace(_deviceName) &&
                    !string.Equals(device.Name, _deviceName, StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }
                var sw = FindPlcSoftware(device);
                if (sw != null) return sw;
            }
            foreach (var device in project.Devices)
            {
                var sw = FindPlcSoftware(device);
                if (sw != null) return sw;
            }
            throw new InvalidOperationException("工程中未找到 PLC Software 设备");
        }

        private static PlcSoftware? FindPlcSoftware(Device device)
        {
            foreach (var item in device.DeviceItems)
            {
                var container = item.GetService<SoftwareContainer>();
                if (container?.Software is PlcSoftware plc)
                    return plc;
            }
            return null;
        }

        private static PlcBlock? FindBlock(PlcSoftware plc, string blockName)
        {
            return plc.BlockGroup.Blocks.FirstOrDefault(
                b => string.Equals(b.Name, blockName, StringComparison.OrdinalIgnoreCase));
        }

        private static CompileReport RunCompile(PlcSoftware plc)
        {
            var compilable = plc.GetService<ICompilable>();
            var cr = compilable.Compile();
            var report = new CompileReport
            {
                Success = cr.State == CompilerResultState.Success && cr.ErrorCount == 0,
                State = cr.State.ToString(),
                ErrorCount = cr.ErrorCount,
                WarningCount = cr.WarningCount,
            };
            CollectMessages(cr.Messages, report.Messages);
            return report;
        }

        private static void CollectMessages(CompilerResultMessageComposition? messages, List<CompileMessage> target)
        {
            if (messages == null) return;
            foreach (var msg in messages)
            {
                if (!string.IsNullOrWhiteSpace(msg.Description))
                {
                    target.Add(new CompileMessage
                    {
                        Severity = msg.State.ToString(),
                        Path = msg.Path ?? string.Empty,
                        Description = msg.Description,
                    });
                }
                CollectMessages(msg.Messages, target);
            }
        }

        public ProjectInspectResult InspectProject(string projectPath, bool readOnlyMode)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var devices = new List<DeviceInfo>();
                foreach (var device in project.Devices)
                {
                    var hasPlc = FindPlcSoftware(device) != null;
                    devices.Add(new DeviceInfo
                    {
                        Name = device.Name,
                        TypeIdentifier = device.TypeIdentifier ?? string.Empty,
                        Rack = 0,
                        Slot = 1,
                        HasPlcSoftware = hasPlc,
                    });
                }
                return new ProjectInspectResult
                {
                    Connected = true,
                    ProjectName = project.Name,
                    ProjectPath = project.Path?.FullName ?? projectPath,
                    TiaVersion = CommandValidator.ApprovedTiaVersion,
                    ReadOnlyMode = readOnlyMode,
                    Devices = devices,
                };
            }
        }

        public List<BlockSummary> ListBlocks(string projectPath)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var plc = ResolvePlcSoftware(project);
                var result = new List<BlockSummary>();
                foreach (var block in plc.BlockGroup.Blocks)
                {
                    var lang = block.ProgrammingLanguage.ToString();
                    result.Add(new BlockSummary
                    {
                        Name = block.Name,
                        Number = block.Number,
                        BlockType = block.GetType().Name,
                        ProgrammingLanguage = lang,
                        IsFailSafe = FailSafeGuard.IsFailSafeBlock(block.Name, lang),
                    });
                }
                return result;
            }
        }

        public BlockSourceRecord ReadBlockSource(string projectPath, string blockName)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var plc = ResolvePlcSoftware(project);
                var block = FindBlock(plc, blockName);
                if (block == null)
                {
                    return new BlockSourceRecord { Exists = false, BlockName = blockName };
                }

                var lang = block.ProgrammingLanguage.ToString();
                var tmpPath = Path.Combine(Path.GetTempPath(), $"tiamcp_exp_{Guid.NewGuid():N}.xml");
                try
                {
                    block.Export(new FileInfo(tmpPath), ExportOptions.WithDefaults);
                    var xml = File.ReadAllText(tmpPath, Encoding.UTF8);
                    return new BlockSourceRecord
                    {
                        Exists = true,
                        BlockName = block.Name,
                        Format = "xml",
                        Source = xml,
                        ProgrammingLanguage = lang,
                        IsFailSafe = FailSafeGuard.IsFailSafeBlock(block.Name, lang),
                    };
                }
                finally
                {
                    if (File.Exists(tmpPath)) File.Delete(tmpPath);
                }
            }
        }

        public List<TagInfo> ReadTags(string projectPath, string? tableName = null)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var plc = ResolvePlcSoftware(project);
                var tags = new List<TagInfo>();
                foreach (var table in plc.TagTableGroup.TagTables)
                {
                    if (!string.IsNullOrWhiteSpace(tableName) &&
                        !string.Equals(table.Name, tableName, StringComparison.OrdinalIgnoreCase))
                        continue;
                    foreach (var tag in table.Tags)
                    {
                        tags.Add(new TagInfo
                        {
                            TableName = table.Name,
                            Name = tag.Name,
                            DataType = tag.DataTypeName ?? string.Empty,
                            LogicalAddress = tag.LogicalAddress ?? string.Empty,
                        });
                    }
                }
                return tags;
            }
        }

        public List<UdtInfo> ReadUdts(string projectPath)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var plc = ResolvePlcSoftware(project);
                var list = new List<UdtInfo>();
                foreach (var udt in plc.TypeGroup.Types)
                {
                    list.Add(new UdtInfo
                    {
                        Name = udt.Name,
                        IsFailSafe = FailSafeGuard.IsFailSafeBlock(udt.Name),
                    });
                }
                return list;
            }
        }

        public List<string> ReadWatchTables(string projectPath)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var plc = ResolvePlcSoftware(project);
                var list = new List<string>();
                foreach (var wt in plc.WatchAndForceTableGroup.WatchTables)
                    list.Add(wt.Name);
                return list;
            }
        }

        public List<string> ReadCrossReferences(string projectPath, string? symbolName = null)
        {
            // 返回所有引用或匹配符号名（简化安全视图）
            var blocks = ListBlocks(projectPath);
            return blocks
                .Where(b => string.IsNullOrWhiteSpace(symbolName) ||
                            b.Name.IndexOf(symbolName!, StringComparison.OrdinalIgnoreCase) >= 0)
                .Select(b => $"{b.BlockType}:{b.Name} (#{b.Number}, {b.ProgrammingLanguage})")
                .ToList();
        }

        public CompileReport Compile(string projectPath)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var plc = ResolvePlcSoftware(project);
                return RunCompile(plc);
            }
        }

        public void WriteBlock(string projectPath, string blockName, string format, string content)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var plc = ResolvePlcSoftware(project);
                var ext = string.Equals(format, "xml", StringComparison.OrdinalIgnoreCase) ? ".xml" : ".scl";
                var tmpFile = Path.Combine(Path.GetTempPath(), $"tiamcp_imp_{blockName}_{Guid.NewGuid():N}{ext}");
                try
                {
                    WriteBlockPayloadFile(tmpFile, content);
                    if (ext == ".xml")
                    {
                        plc.BlockGroup.Blocks.Import(new FileInfo(tmpFile), ImportOptions.Override);
                    }
                    else
                    {
                        var extGroup = plc.ExternalSourceGroup;
                        var sourceName = Path.GetFileName(tmpFile);
                        var extSrc = extGroup.ExternalSources.CreateFromFile(sourceName, tmpFile);
                        try
                        {
                            extSrc.GenerateBlocksFromSource(GenerateBlockOption.None);
                        }
                        finally
                        {
                            extSrc.Delete();
                        }
                    }
                }
                finally
                {
                    if (File.Exists(tmpFile)) File.Delete(tmpFile);
                }
            }
        }

        public void DeleteBlock(string projectPath, string blockName)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var plc = ResolvePlcSoftware(project);
                var block = FindBlock(plc, blockName);
                block?.Delete();
            }
        }

        public void UpsertTag(string projectPath, TagWriteRequest request)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var plc = ResolvePlcSoftware(project);
                var table = plc.TagTableGroup.TagTables.FirstOrDefault(
                    t => string.Equals(t.Name, request.TableName, StringComparison.OrdinalIgnoreCase))
                    ?? plc.TagTableGroup.TagTables.Create(request.TableName);

                var existing = table.Tags.FirstOrDefault(
                    t => string.Equals(t.Name, request.TagName, StringComparison.OrdinalIgnoreCase));
                existing?.Delete();
                table.Tags.Create(request.TagName, request.DataType, request.LogicalAddress);
            }
        }

        public void DeleteTag(string projectPath, string tableName, string tagName)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                var plc = ResolvePlcSoftware(project);
                var table = plc.TagTableGroup.TagTables.FirstOrDefault(
                    t => string.Equals(t.Name, tableName, StringComparison.OrdinalIgnoreCase));
                var existing = table?.Tags.FirstOrDefault(
                    t => string.Equals(t.Name, tagName, StringComparison.OrdinalIgnoreCase));
                existing?.Delete();
            }
        }

        public SaveOrArchiveResult SaveOrArchive(string projectPath, string action, string? archiveDir = null)
        {
            using (var tia = AttachOrCreate())
            {
                var project = GetOrOpenProject(tia, projectPath);
                if (string.Equals(action, "archive", StringComparison.OrdinalIgnoreCase))
                {
                    var dir = string.IsNullOrWhiteSpace(archiveDir)
                        ? Path.Combine(Path.GetDirectoryName(projectPath) ?? ".", "archives")
                        : archiveDir!;
                    Directory.CreateDirectory(dir);
                    var archiveName = $"{project.Name}_{DateTime.UtcNow:yyyyMMdd_HHmmss}.zap21";
                    project.Archive(new DirectoryInfo(dir), archiveName, ProjectArchivationMode.Compressed);
                    return new SaveOrArchiveResult
                    {
                        Ok = true,
                        Action = "archive",
                        ArchivePath = Path.Combine(dir, archiveName),
                    };
                }
                project.Save();
                return new SaveOrArchiveResult { Ok = true, Action = "save" };
            }
        }
#else
        private static NotSupportedException NotAvailable() =>
            new NotSupportedException(
                "TIA Portal V21 Openness 未链接。请设置 TIA_INSTALL_DIR 并使用 net48 目标重新构建 TiaMcp.Server。"
            );

        public ProjectInspectResult InspectProject(string projectPath, bool readOnlyMode) => throw NotAvailable();
        public List<BlockSummary> ListBlocks(string projectPath) => throw NotAvailable();
        public BlockSourceRecord ReadBlockSource(string projectPath, string blockName) => throw NotAvailable();
        public List<TagInfo> ReadTags(string projectPath, string? tableName = null) => throw NotAvailable();
        public List<UdtInfo> ReadUdts(string projectPath) => throw NotAvailable();
        public List<string> ReadWatchTables(string projectPath) => throw NotAvailable();
        public List<string> ReadCrossReferences(string projectPath, string? symbolName = null) => throw NotAvailable();
        public CompileReport Compile(string projectPath) => throw NotAvailable();
        public void WriteBlock(string projectPath, string blockName, string format, string content) => throw NotAvailable();
        public void DeleteBlock(string projectPath, string blockName) => throw NotAvailable();
        public void UpsertTag(string projectPath, TagWriteRequest request) => throw NotAvailable();
        public void DeleteTag(string projectPath, string tableName, string tagName) => throw NotAvailable();
        public SaveOrArchiveResult SaveOrArchive(string projectPath, string action, string? archiveDir = null) => throw NotAvailable();
#endif
    }
}
