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
    /// tia-mcp 工具注册表与调度器（默认只注册 5 个 L0/L1 只读工具；显式 --allow-write 才注册 5 个 L2 写工具）。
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
            var pipeline = new GuardedWritePipeline(session, snapshots, options);

            _projectTools = new ProjectTools(session, options);
            _blockTools = new BlockTools(session, pipeline, options);
            _tagTools = new TagTools(pipeline);
            _compileTools = new CompileTools(session, options);
            _ladderTools = new LadderTools();
            _undoTools = new UndoTools(pipeline, snapshots);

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
                BuildSchema(
                    Prop("projectPath", "string", "可选 TIA V21 工程路径（.ap21）；未提供时沿用启动参数预设路径")
                ),
                roAnn,
                args => _projectTools.Inspect(GetString(args, "projectPath"))
            );

            Register(
                "tia_plc_read",
                "统一只读读取块列表、块源码/XML、UDT、标签表、监控表与交叉引用。",
                BuildSchema(
                    Prop("projectPath", "string", "可选 TIA V21 工程路径（.ap21）"),
                    Prop(
                        "kind",
                        "string",
                        "读取目标类型",
                        required: true,
                        enumValues: new[] { "blocks", "block_source", "tags", "udts", "watch_tables", "cross_references" }
                    ),
                    Prop("name", "string", "块名、标签表名或符号名（kind=block_source 时必填）")
                ),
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
                BuildSchema(
                    Prop("projectPath", "string", "可选 TIA V21 工程路径（.ap21）")
                ),
                roAnn,
                args => _compileTools.Check(GetString(args, "projectPath"))
            );

            Register(
                "tia_ladder_generate_xml",
                "调用内置 CartGen 将通过 Schema 校验的 LadderSpec JSON 转为 SimaticML LAD XML（不写项目）。",
                BuildSchema(
                    Prop("ladderSpecJson", "string", "符合 contracts/ladder_spec.schema.json 的 LadderSpec JSON 字符串", required: true)
                ),
                roAnn,
                args => _ladderTools.GenerateXml(GetString(args, "ladderSpecJson") ?? string.Empty)
            );

            Register(
                "tia_snapshot_list",
                "只读查询持久化 UndoJournal 快照列表（按时间倒序返回元数据，不含完整源码）。",
                BuildSchema(
                    Prop("limit", "integer", "最多返回快照条数（默认 20，最大 200）"),
                    Prop("includeUndone", "boolean", "是否包含已回滚的快照（默认 false）")
                ),
                roAnn,
                args => _undoTools.ListSnapshots(
                    GetInt(args, "limit", 20),
                    GetBool(args, "includeUndone", false)
                )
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

            var editItemSchema = BuildSchema(
                Prop("startLine", "integer", "起始行号（从 1 开始，含）", required: true),
                Prop("endLine", "integer", "结束行号（从 1 开始，含）", required: true),
                Prop("replacement", "string", "替换指定行范围的新文本内容", required: true)
            );

            Register(
                "tia_block_write",
                "受控导入或精准行级编辑 SCL/XML 块：拒绝 F-Block → 乐观锁校验 → 写前快照 → 编译验证 → 新增错误自动回滚。",
                BuildSchema(
                    Prop("projectPath", "string", "可选 TIA V21 工程路径（.ap21）"),
                    Prop("blockName", "string", "目标块名称（须字母开头且仅含字母数字下划线）", required: true),
                    Prop("format", "string", "源码格式（scl 或 xml，默认 scl）", enumValues: new[] { "scl", "xml" }),
                    Prop("content", "string", "整块覆盖写入的 SCL 或 SimaticML XML 源码"),
                    Prop("edits", "array", "精准行级局部编辑列表（与现有块格式必须一致）", items: editItemSchema),
                    Prop("expectedHash", "string", "可选乐观锁 SHA-256 内容哈希，防止并发覆盖"),
                    Prop("programmingLanguage", "string", "可选声明编程语言（如 SCL / LAD / F_LAD）")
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
                BuildSchema(
                    Prop("projectPath", "string", "可选 TIA V21 工程路径（.ap21）"),
                    Prop("action", "string", "标签写操作类型", required: true, enumValues: new[] { "upsert", "create", "update", "delete" }),
                    Prop("tableName", "string", "PLC 变量表名称（默认 Default tag table）"),
                    Prop("tagName", "string", "标签名称（禁止修改含 ESTOP/SAFETY 等安全关键词标签）", required: true),
                    Prop("dataType", "string", "数据类型（如 Bool / Int / Real / Word）"),
                    Prop("logicalAddress", "string", "逻辑地址（如 %I0.0、%Q0.1、%MW10）"),
                    Prop("comment", "string", "可选标签注释")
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
                BuildSchema(
                    Prop("projectPath", "string", "可选 TIA V21 工程路径（.ap21）"),
                    Prop(
                        "fbNames",
                        "array",
                        "要聚合挂载至 MasterIO 与 OB1 Main 的非安全 FB 名称列表",
                        required: true,
                        items: new Dictionary<string, object>
                        {
                            ["type"] = "string",
                            ["description"] = "功能块（FB）名称",
                        }
                    )
                ),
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
                BuildSchema(
                    Prop("projectPath", "string", "可选 TIA V21 工程路径（.ap21）"),
                    Prop("action", "string", "保存或归档动作", required: true, enumValues: new[] { "save", "archive" }),
                    Prop("archiveDir", "string", "可选归档输出目录（仅 action=archive 时生效）")
                ),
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
                BuildSchema(
                    Prop("projectPath", "string", "可选 TIA V21 工程路径（.ap21）"),
                    Prop("snapshotId", "string", "可选指定回滚快照 ID；省略时回滚最新一条未撤销快照")
                ),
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

        private sealed class SchemaField
        {
            public string Name { get; set; } = string.Empty;
            public string Type { get; set; } = "string";
            public string Description { get; set; } = string.Empty;
            public bool Required { get; set; }
            public string[]? EnumValues { get; set; }
            public Dictionary<string, object>? Items { get; set; }
        }

        private static SchemaField Prop(
            string name,
            string type,
            string description,
            bool required = false,
            string[]? enumValues = null,
            Dictionary<string, object>? items = null) =>
            new SchemaField
            {
                Name = name,
                Type = type,
                Description = description,
                Required = required,
                EnumValues = enumValues,
                Items = items,
            };

        private static Dictionary<string, object> BuildSchema(params SchemaField[] fields)
        {
            var props = new Dictionary<string, object>();
            var required = new List<string>();
            foreach (var f in fields)
            {
                var def = new Dictionary<string, object>
                {
                    ["type"] = f.Type,
                    ["description"] = f.Description,
                };
                if (f.EnumValues != null && f.EnumValues.Length > 0)
                    def["enum"] = f.EnumValues;
                if (f.Items != null)
                    def["items"] = f.Items;
                props[f.Name] = def;
                if (f.Required)
                    required.Add(f.Name);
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

        private static int GetInt(JsonElement? args, string propertyName, int defaultValue)
        {
            if (args == null || args.Value.ValueKind != JsonValueKind.Object)
                return defaultValue;
            if (!args.Value.TryGetProperty(propertyName, out var prop))
                return defaultValue;
            if (prop.ValueKind == JsonValueKind.Number && prop.TryGetInt32(out var val))
                return val;
            if (prop.ValueKind == JsonValueKind.String && int.TryParse(prop.GetString(), out var parsed))
                return parsed;
            return defaultValue;
        }

        private static bool GetBool(JsonElement? args, string propertyName, bool defaultValue)
        {
            if (args == null || args.Value.ValueKind != JsonValueKind.Object)
                return defaultValue;
            if (!args.Value.TryGetProperty(propertyName, out var prop))
                return defaultValue;
            if (prop.ValueKind == JsonValueKind.True)
                return true;
            if (prop.ValueKind == JsonValueKind.False)
                return false;
            if (prop.ValueKind == JsonValueKind.String && bool.TryParse(prop.GetString(), out var parsed))
                return parsed;
            return defaultValue;
        }

        private static T Deserialize<T>(JsonElement? args) where T : new()
        {
            if (args == null || args.Value.ValueKind != JsonValueKind.Object)
                return new T();
            return JsonSerializer.Deserialize<T>(args.Value.GetRawText(), JsonOpts) ?? new T();
        }
    }
}
