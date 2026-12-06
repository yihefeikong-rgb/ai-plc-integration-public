using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Xml.Linq;
using TiaMcp.Contracts;

namespace TiaMcp.Server.Openness
{
    /// <summary>
    /// 内存仿真 TIA Portal V21 工程会话（供 --fake-session 模式在无 TIA 环境及 CI 中通过真实 Stdio JSON-RPC 运行）。
    /// 严守工程态边界：内置示例普通块、Fail-Safe 块与基础标签表，支持模拟编译失败以验证自动回滚。
    /// </summary>
    public sealed class InMemoryTiaSession : ITiaSession
    {
        private readonly string _deviceName;
        private readonly object _sync = new object();

        public Dictionary<string, BlockSourceRecord> Blocks { get; } =
            new Dictionary<string, BlockSourceRecord>(StringComparer.OrdinalIgnoreCase);

        public List<TagInfo> Tags { get; } = new List<TagInfo>();
        public List<UdtInfo> Udts { get; } = new List<UdtInfo>();
        public List<string> WatchTables { get; } = new List<string>();

        private static readonly Regex BlockHeaderRegex = new Regex(
            @"^\s*(FUNCTION_BLOCK|FUNCTION|ORGANIZATION_BLOCK|DATA_BLOCK)\b",
            RegexOptions.IgnoreCase | RegexOptions.Multiline | RegexOptions.Compiled
        );

        public InMemoryTiaSession(string deviceName = CommandValidator.ApprovedDeviceName)
        {
            _deviceName = string.IsNullOrWhiteSpace(deviceName)
                ? CommandValidator.ApprovedDeviceName
                : deviceName;
            SeedDefaultProject();
        }

        private void SeedDefaultProject()
        {
            Blocks["Main"] = new BlockSourceRecord
            {
                Exists = true,
                BlockName = "Main",
                Format = "scl",
                ProgrammingLanguage = "SCL",
                IsFailSafe = false,
                Source = string.Join("\n", new[]
                {
                    "ORGANIZATION_BLOCK \"Main\"",
                    "TITLE = Main Program Sweep (Cycle)",
                    "{ S7_Optimized_Access := 'TRUE' }",
                    "VERSION : 0.1",
                    "BEGIN",
                    "    // Default OB1 entry",
                    "END_ORGANIZATION_BLOCK"
                }),
            };

            Blocks["MotorCtrl_FB"] = new BlockSourceRecord
            {
                Exists = true,
                BlockName = "MotorCtrl_FB",
                Format = "scl",
                ProgrammingLanguage = "SCL",
                IsFailSafe = false,
                Source = string.Join("\n", new[]
                {
                    "FUNCTION_BLOCK \"MotorCtrl_FB\"",
                    "TITLE = Standard Motor Control",
                    "{ S7_Optimized_Access := 'TRUE' }",
                    "VERSION : 0.1",
                    "VAR_INPUT",
                    "    iStart : Bool;",
                    "    iStop : Bool;",
                    "END_VAR",
                    "VAR_OUTPUT",
                    "    oMotorRun : Bool;",
                    "END_VAR",
                    "BEGIN",
                    "    IF #iStop THEN",
                    "        #oMotorRun := FALSE;",
                    "    ELSIF #iStart THEN",
                    "        #oMotorRun := TRUE;",
                    "    END_IF;",
                    "END_FUNCTION_BLOCK"
                }),
            };

            Blocks["Conveyor_LAD"] = new BlockSourceRecord
            {
                Exists = true,
                BlockName = "Conveyor_LAD",
                Format = "xml",
                ProgrammingLanguage = "LAD",
                IsFailSafe = false,
                Source = string.Join("\n", new[]
                {
                    "<?xml version=\"1.0\" encoding=\"utf-8\"?>",
                    "<Document>",
                    "  <Engineering version=\"V21\" />",
                    "  <SW.Blocks.FB ID=\"0\">",
                    "    <AttributeList>",
                    "      <Name>Conveyor_LAD</Name>",
                    "      <ProgrammingLanguage>LAD</ProgrammingLanguage>",
                    "    </AttributeList>",
                    "  </SW.Blocks.FB>",
                    "</Document>"
                }),
            };

            Blocks["F_SafetyMain"] = new BlockSourceRecord
            {
                Exists = true,
                BlockName = "F_SafetyMain",
                Format = "xml",
                ProgrammingLanguage = "F_LAD",
                IsFailSafe = true,
                Source = "<Document><Engineering version=\"V21\" /><SW.Blocks.FB ID=\"0\"><AttributeList><Name>F_SafetyMain</Name><ProgrammingLanguage>F_LAD</ProgrammingLanguage></AttributeList></SW.Blocks.FB></Document>",
            };

            Blocks["Safety_Interlock"] = new BlockSourceRecord
            {
                Exists = true,
                BlockName = "Safety_Interlock",
                Format = "scl",
                ProgrammingLanguage = "F_FBD",
                IsFailSafe = true,
                Source = "// Fail-Safe Safety Interlock Block (Read-Only)",
            };

            Tags.AddRange(new[]
            {
                new TagInfo
                {
                    TableName = "Default tag table",
                    Name = "iStart",
                    DataType = "Bool",
                    LogicalAddress = "%I0.0",
                    Comment = "启动按钮",
                },
                new TagInfo
                {
                    TableName = "Default tag table",
                    Name = "iStop",
                    DataType = "Bool",
                    LogicalAddress = "%I0.1",
                    Comment = "停止按钮",
                },
                new TagInfo
                {
                    TableName = "Default tag table",
                    Name = "iESTOP_Hw",
                    DataType = "Bool",
                    LogicalAddress = "%I0.2",
                    Comment = "硬件急停反馈（安全标签只读）",
                },
                new TagInfo
                {
                    TableName = "Default tag table",
                    Name = "oMotorRun",
                    DataType = "Bool",
                    LogicalAddress = "%Q0.0",
                    Comment = "电机运行输出",
                },
            });

            Udts.Add(new UdtInfo
            {
                Name = "UDT_MotorState",
                IsFailSafe = false,
                XmlContent = "<Document><Engineering version=\"V21\" /><SW.Types.PlcStruct ID=\"0\"><AttributeList><Name>UDT_MotorState</Name></AttributeList></SW.Types.PlcStruct></Document>",
            });

            WatchTables.Add("Watch table_1");
        }

        public ProjectInspectResult InspectProject(string projectPath, bool readOnlyMode)
        {
            var projName = Path.GetFileNameWithoutExtension(projectPath);
            if (string.IsNullOrWhiteSpace(projName))
                projName = "demo_V21";

            return new ProjectInspectResult
            {
                Connected = true,
                ProjectName = projName,
                ProjectPath = projectPath,
                TiaVersion = CommandValidator.ApprovedTiaVersion,
                ReadOnlyMode = readOnlyMode,
                Devices = new List<DeviceInfo>
                {
                    new DeviceInfo
                    {
                        Name = _deviceName,
                        TypeIdentifier = "System:Device.S71500",
                        Rack = 0,
                        Slot = 1,
                        HasPlcSoftware = true,
                    },
                },
            };
        }

        public List<BlockSummary> ListBlocks(string projectPath)
        {
            lock (_sync)
            {
                return Blocks.Values.Select((b, idx) => new BlockSummary
                {
                    Name = b.BlockName,
                    Number = b.BlockName.Equals("Main", StringComparison.OrdinalIgnoreCase) ? 1 : 100 + idx,
                    BlockType = InferBlockType(b),
                    ProgrammingLanguage = b.ProgrammingLanguage,
                    IsFailSafe = b.IsFailSafe,
                }).ToList();
            }
        }

        public BlockSourceRecord ReadBlockSource(string projectPath, string blockName)
        {
            lock (_sync)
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
        }

        public List<TagInfo> ReadTags(string projectPath, string? tableName = null)
        {
            lock (_sync)
            {
                return Tags
                    .Where(t => string.IsNullOrWhiteSpace(tableName) ||
                                string.Equals(t.TableName, tableName, StringComparison.OrdinalIgnoreCase))
                    .Select(t => new TagInfo
                    {
                        TableName = t.TableName,
                        Name = t.Name,
                        DataType = t.DataType,
                        LogicalAddress = t.LogicalAddress,
                        Comment = t.Comment,
                    })
                    .ToList();
            }
        }

        public List<UdtInfo> ReadUdts(string projectPath)
        {
            lock (_sync)
            {
                return new List<UdtInfo>(Udts);
            }
        }

        public List<string> ReadWatchTables(string projectPath)
        {
            lock (_sync)
            {
                return new List<string>(WatchTables);
            }
        }

        public List<string> ReadCrossReferences(string projectPath, string? symbolName = null)
        {
            lock (_sync)
            {
                return Blocks.Values
                    .Where(b => string.IsNullOrWhiteSpace(symbolName) ||
                                b.BlockName.IndexOf(symbolName!, StringComparison.OrdinalIgnoreCase) >= 0 ||
                                b.Source.IndexOf(symbolName!, StringComparison.OrdinalIgnoreCase) >= 0)
                    .Select(b => $"{InferBlockType(b)}:{b.BlockName} ({b.ProgrammingLanguage})")
                    .ToList();
            }
        }

        public CompileReport Compile(string projectPath)
        {
            lock (_sync)
            {
                var errors = new List<CompileMessage>();
                foreach (var block in Blocks.Values)
                {
                    ValidateBlockForCompile(block, errors);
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
        }

        public void WriteBlock(string projectPath, string blockName, string format, string content)
        {
            lock (_sync)
            {
                var normFormat = string.IsNullOrWhiteSpace(format) ? "scl" : format.Trim().ToLowerInvariant();
                Blocks[blockName] = new BlockSourceRecord
                {
                    Exists = true,
                    BlockName = blockName,
                    Format = normFormat,
                    Source = content,
                    ProgrammingLanguage = normFormat == "xml" ? "LAD" : "SCL",
                    IsFailSafe = FailSafeGuard.IsFailSafeBlock(blockName, normFormat == "xml" ? "LAD" : "SCL"),
                };
            }
        }

        public void DeleteBlock(string projectPath, string blockName)
        {
            lock (_sync)
            {
                Blocks.Remove(blockName);
            }
        }

        public void UpsertTag(string projectPath, TagWriteRequest request)
        {
            lock (_sync)
            {
                Tags.RemoveAll(t =>
                    string.Equals(t.TableName, request.TableName, StringComparison.OrdinalIgnoreCase) &&
                    string.Equals(t.Name, request.TagName, StringComparison.OrdinalIgnoreCase));
                Tags.Add(new TagInfo
                {
                    TableName = string.IsNullOrWhiteSpace(request.TableName) ? "Default tag table" : request.TableName,
                    Name = request.TagName,
                    DataType = request.DataType,
                    LogicalAddress = request.LogicalAddress,
                    Comment = request.Comment,
                });
            }
        }

        public void DeleteTag(string projectPath, string tableName, string tagName)
        {
            lock (_sync)
            {
                Tags.RemoveAll(t =>
                    string.Equals(t.TableName, tableName, StringComparison.OrdinalIgnoreCase) &&
                    string.Equals(t.Name, tagName, StringComparison.OrdinalIgnoreCase));
            }
        }

        public SaveOrArchiveResult SaveOrArchive(string projectPath, string action, string? archiveDir = null) =>
            new SaveOrArchiveResult
            {
                Ok = true,
                Action = action,
                ArchivePath = string.Equals(action, "archive", StringComparison.OrdinalIgnoreCase)
                    ? Path.Combine(string.IsNullOrWhiteSpace(archiveDir) ? "." : archiveDir!, "demo_V21_fake.zap21")
                    : null,
            };

        private static string InferBlockType(BlockSourceRecord block)
        {
            if (block.BlockName.Equals("Main", StringComparison.OrdinalIgnoreCase) ||
                block.Source.IndexOf("ORGANIZATION_BLOCK", StringComparison.OrdinalIgnoreCase) >= 0)
                return "OB";
            if (block.Source.IndexOf("DATA_BLOCK", StringComparison.OrdinalIgnoreCase) >= 0)
                return "DB";
            if (Regex.IsMatch(block.Source, @"\bFUNCTION\b", RegexOptions.IgnoreCase) &&
                block.Source.IndexOf("FUNCTION_BLOCK", StringComparison.OrdinalIgnoreCase) < 0)
                return "FC";
            return "FB";
        }

        private static void ValidateBlockForCompile(BlockSourceRecord block, List<CompileMessage> errors)
        {
            if (block.IsFailSafe)
                return;

            var source = block.Source ?? string.Empty;
            if (string.Equals(block.Format, "xml", StringComparison.OrdinalIgnoreCase))
            {
                try
                {
                    XDocument.Parse(source);
                }
                catch (Exception ex)
                {
                    errors.Add(new CompileMessage
                    {
                        Severity = "Error",
                        Path = block.BlockName,
                        Description = $"Simulated SimaticML XML parse error: {ex.Message}",
                        Line = 1,
                    });
                }
                return;
            }

            if (source.IndexOf("SYNTAX_ERROR", StringComparison.OrdinalIgnoreCase) >= 0 ||
                source.IndexOf("COMPILE_ERROR", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                errors.Add(new CompileMessage
                {
                    Severity = "Error",
                    Path = block.BlockName,
                    Description = "Simulated SCL compile error marker detected",
                    Line = 1,
                });
                return;
            }

            var stripped = StripCommentsAndStrings(source);
            stripped = Regex.Replace(
                stripped,
                @"^\s*TITLE\s*=[^\r\n]*",
                " ",
                RegexOptions.IgnoreCase | RegexOptions.Multiline
            );
            if (!BlockHeaderRegex.IsMatch(stripped))
            {
                errors.Add(new CompileMessage
                {
                    Severity = "Error",
                    Path = block.BlockName,
                    Description = "Missing SCL block declaration header (FUNCTION_BLOCK / FUNCTION / ORGANIZATION_BLOCK / DATA_BLOCK)",
                    Line = 1,
                });
                return;
            }

            CheckKeywordBalance(stripped, block.BlockName, "FUNCTION_BLOCK", "END_FUNCTION_BLOCK", errors);
            CheckKeywordBalance(stripped, block.BlockName, "FUNCTION", "END_FUNCTION", errors);
            CheckKeywordBalance(stripped, block.BlockName, "ORGANIZATION_BLOCK", "END_ORGANIZATION_BLOCK", errors);
            CheckKeywordBalance(stripped, block.BlockName, "DATA_BLOCK", "END_DATA_BLOCK", errors);
            CheckKeywordBalance(stripped, block.BlockName, "IF", "END_IF", errors);
            CheckKeywordBalance(stripped, block.BlockName, "CASE", "END_CASE", errors);
            CheckKeywordBalance(stripped, block.BlockName, "FOR", "END_FOR", errors);
            CheckKeywordBalance(stripped, block.BlockName, "WHILE", "END_WHILE", errors);

            if (Regex.IsMatch(stripped, @":=\s*;", RegexOptions.Compiled))
            {
                errors.Add(new CompileMessage
                {
                    Severity = "Error",
                    Path = block.BlockName,
                    Description = "Empty right-hand expression in assignment statement (':= ;')",
                    Line = 1,
                });
            }
        }

        private static void CheckKeywordBalance(
            string strippedSource,
            string blockName,
            string openKeyword,
            string closeKeyword,
            List<CompileMessage> errors)
        {
            var openCount = Regex.Matches(strippedSource, $@"\b{openKeyword}\b", RegexOptions.IgnoreCase).Count;
            var closeCount = Regex.Matches(strippedSource, $@"\b{closeKeyword}\b", RegexOptions.IgnoreCase).Count;
            if (openCount != closeCount)
            {
                errors.Add(new CompileMessage
                {
                    Severity = "Error",
                    Path = blockName,
                    Description = $"Unbalanced SCL keywords: {openKeyword} ({openCount}) vs {closeKeyword} ({closeCount})",
                    Line = 1,
                });
            }
        }

        private static string StripCommentsAndStrings(string source)
        {
            var sb = new StringBuilder(source.Length);
            int i = 0;
            while (i < source.Length)
            {
                // // 单行注释
                if (i + 1 < source.Length && source[i] == '/' && source[i + 1] == '/')
                {
                    while (i < source.Length && source[i] != '\n')
                        i++;
                    sb.Append(' ');
                    continue;
                }
                // (* ... *) 块注释
                if (i + 1 < source.Length && source[i] == '(' && source[i + 1] == '*')
                {
                    i += 2;
                    while (i + 1 < source.Length && !(source[i] == '*' && source[i + 1] == ')'))
                        i++;
                    i = Math.Min(source.Length, i + 2);
                    sb.Append(' ');
                    continue;
                }
                // '...' 单引号字符串或 "..." 双引号标识符（替换为占位符避免误触发 := ; 空右值）
                if (source[i] == '\'' || source[i] == '"')
                {
                    var quote = source[i];
                    i++;
                    while (i < source.Length && source[i] != quote)
                        i++;
                    if (i < source.Length) i++;
                    sb.Append(quote == '\'' ? " _STR_ " : " _ID_ ");
                    continue;
                }

                sb.Append(source[i]);
                i++;
            }
            return sb.ToString();
        }
    }
}
