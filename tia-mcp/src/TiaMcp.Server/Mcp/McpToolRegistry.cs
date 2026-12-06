using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using TiaMcp.Contracts;
using TiaMcp.Server.Openness;
using TiaMcp.Server.Safety;
using TiaMcp.Server.Tools;

namespace TiaMcp.Server.Mcp
{
    /// <summary>
    /// tia-mcp 工具注册表与调度器（默认只注册 4 个 L0/L1 只读工具；显式 --allow-write 才注册 5 个 L2 写工具）。
    /// 所有工具名与 MCP Annotations 与 contracts/tool_annotations.json 严格一致。
    /// </summary>
    public sealed class McpToolRegistry
    {
        private readonly Dictionary<string, (McpToolDescriptor Descriptor, Func<JsonElement?, object> Handler)> _tools =
            new Dictionary<string, (McpToolDescriptor, Func<JsonElement?, object>)>(StringComparer.Ordinal);

        private readonly CliOptions _options;
        private readonly ProjectTools _projectTools;
        private readonly BlockTools _blockTools;
        private readonly TagTools _tagTools;
        private readonly CompileTools _compileTools;
        private readonly LadderTools _ladderTools;
        private readonly UndoTools _undoTools;

        private static readonly JsonSerializerOptions JsonOpts = new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
        };

        public McpToolRegistry(CliOptions options, ITiaSession session, SnapshotManager snapshots)
        {
            _options = options ?? throw new ArgumentNullException(nameof(options));
            var pipeline = new GuardedWritePipeline(
                session,
                snapshots,
                options.ProjectPath,
                allowDefaultProjectFallback: options.FakeSession
            );

            _projectTools = new ProjectTools(session, options);
            _blockTools = new BlockTools(session, pipeline, options);
            _tagTools = new TagTools(pipeline);
            _compileTools = new CompileTools(session, options);
            _ladderTools = new LadderTools();
            _undoTools = new UndoTools(pipeline);

            RegisterReadOnlyTools();
            if (_options.AllowWrite)
            {
                RegisterWriteTools();
            }
        }

        public IReadOnlyList<McpToolDescriptor> ListTools() =>
            _tools.Values.Select(entry => entry.Descriptor).ToList();

        public bool HasTool(string name) => _tools.ContainsKey(name);

        public object Invoke(string toolName, JsonElement? arguments)
        {
            if (!_tools.TryGetValue(toolName, out var entry))
            {
                throw new KeyNotFoundException(
                    $"工具未注册或当前处于只读模式（需 --allow-write）: {toolName}"
                );
            }
            return entry.Handler(arguments);
        }

        private void RegisterReadOnlyTools()
        {
            var roAnn = new McpToolAnnotation
            {
                ReadOnlyHint = true,
                DestructiveHint = false,
                IdempotentHint = true,
                OpenWorldHint = false,
            };

            Register(
                "tia_project_inspect",
                "只读连接运行中 TIA Portal V21，返回项目信息、设备树、CPU/机架插槽与只读状态。",
                Schema(("projectPath", "string", false)),
                roAnn,
                args => _projectTools.Inspect(GetString(args, "projectPath"))
            );

            Register(
                "tia_plc_read",
                "统一只读读取块列表、块源码/XML、UDT、标签表、监控表与交叉引用。",
                Schema(("projectPath", "string", false), ("kind", "string", true), ("name", "string", false)),
                roAnn,
                args => _blockTools.Read(
                    GetString(args, "projectPath"),
                    GetString(args, "kind") ?? "blocks",
                    GetString(args, "name")
                )
            );

            Register(
                "tia_compile_check",
                "执行只读编译检查与一致性检查，返回结构化错误列表。",
                Schema(("projectPath", "string", false)),
                roAnn,
                args => _compileTools.Check(GetString(args, "projectPath"))
            );

            Register(
                "tia_ladder_generate_xml",
                "调用内置 CartGen 将通过 Schema 校验的 LadderSpec JSON 转为 SimaticML LAD XML（不写项目）。",
                Schema(("ladderSpecJson", "string", true)),
                roAnn,
                args => _ladderTools.GenerateXml(GetString(args, "ladderSpecJson") ?? string.Empty)
            );
        }

        private void RegisterWriteTools()
        {
            var rwAnn = new McpToolAnnotation
            {
                ReadOnlyHint = false,
                DestructiveHint = true,
                IdempotentHint = false,
                OpenWorldHint = false,
            };

            Register(
                "tia_block_write",
                "受控导入或精准行级编辑 SCL/XML 块：拒绝 F-Block → 乐观锁校验 → 写前快照 → 编译验证 → 新增错误自动回滚。",
                Schema(
                    ("projectPath", "string", false),
                    ("blockName", "string", true),
                    ("format", "string", false),
                    ("content", "string", false),
                    ("edits", "array", false),
                    ("expectedHash", "string", false),
                    ("programmingLanguage", "string", false)
                ),
                rwAnn,
                args =>
                {
                    var req = Deserialize<BlockWriteRequest>(args);
                    return _blockTools.WriteBlock(req);
                }
            );

            Register(
                "tia_tag_write",
                "创建/更新/删除 PLC 标签，写前执行安全标签拦截、地址冲突检查与快照持久化。",
                Schema(
                    ("projectPath", "string", false),
                    ("action", "string", true),
                    ("tableName", "string", false),
                    ("tagName", "string", true),
                    ("dataType", "string", false),
                    ("logicalAddress", "string", false),
                    ("comment", "string", false)
                ),
                rwAnn,
                args =>
                {
                    var req = Deserialize<TagWriteRequest>(args);
                    return _tagTools.WriteTag(req);
                }
            );

            Register(
                "tia_ob1_wire_fb",
                "将指定 FB 自动聚合进 MasterIO 并挂载至 OB1 Main（写前快照 + 编译校验 + 失败自动回滚）。",
                Schema(("projectPath", "string", false), ("fbNames", "array", true)),
                rwAnn,
                args =>
                {
                    var req = Deserialize<Ob1WireRequest>(args);
                    return _blockTools.WireOb1(req);
                }
            );

            Register(
                "tia_project_save_or_archive",
                "保存工程或生成时间戳 .zap21 归档备份。",
                Schema(("projectPath", "string", false), ("action", "string", true), ("archiveDir", "string", false)),
                rwAnn,
                args => _projectTools.SaveOrArchive(
                    GetString(args, "projectPath"),
                    GetString(args, "action") ?? "save",
                    GetString(args, "archiveDir")
                )
            );

            Register(
                "tia_undo",
                "从持久化 UndoJournal 恢复上一次写前快照（支持进程重启后跨会话回滚）。",
                Schema(("projectPath", "string", false), ("snapshotId", "string", false)),
                rwAnn,
                args => _undoTools.Undo(GetString(args, "projectPath"), GetString(args, "snapshotId"))
            );
        }

        private void Register(
            string name,
            string description,
            Dictionary<string, object> inputSchema,
            McpToolAnnotation annotations,
            Func<JsonElement?, object> handler)
        {
            _tools[name] = (
                new McpToolDescriptor
                {
                    Name = name,
                    Description = description,
                    InputSchema = inputSchema,
                    Annotations = annotations,
                },
                handler
            );
        }

        private static Dictionary<string, object> Schema(params (string Name, string Type, bool Required)[] fields)
        {
            var props = new Dictionary<string, object>();
            var required = new List<string>();
            foreach (var (name, type, req) in fields)
            {
                props[name] = new Dictionary<string, object> { ["type"] = type };
                if (req) required.Add(name);
            }
            return new Dictionary<string, object>
            {
                ["type"] = "object",
                ["properties"] = props,
                ["required"] = required,
            };
        }

        private static string? GetString(JsonElement? args, string propertyName)
        {
            if (args == null || args.Value.ValueKind != JsonValueKind.Object)
                return null;
            if (!args.Value.TryGetProperty(propertyName, out var prop))
                return null;
            return prop.ValueKind == JsonValueKind.String ? prop.GetString() : prop.ToString();
        }

        private static T Deserialize<T>(JsonElement? args) where T : new()
        {
            if (args == null || args.Value.ValueKind != JsonValueKind.Object)
                return new T();
            return JsonSerializer.Deserialize<T>(args.Value.GetRawText(), JsonOpts) ?? new T();
        }
    }
}
