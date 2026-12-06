using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using System.Xml.Linq;

namespace TiaMcp.CartGen
{
    public sealed class LadderSpec
    {
        [JsonPropertyName("blockName")]
        public string BlockName { get; set; } = string.Empty;

        [JsonPropertyName("blockNumber")]
        public int BlockNumber { get; set; } = 100;

        [JsonPropertyName("description")]
        public string? Description { get; set; }

        [JsonPropertyName("interface")]
        public InterfaceSpec? Interface { get; set; }

        [JsonPropertyName("networks")]
        public List<NetworkSpec>? Networks { get; set; }
    }

    public sealed class InterfaceSpec
    {
        [JsonPropertyName("inputs")]
        public List<VariableSpec>? Inputs { get; set; }

        [JsonPropertyName("outputs")]
        public List<VariableSpec>? Outputs { get; set; }

        [JsonPropertyName("local")]
        public List<VariableSpec>? Local { get; set; }
    }

    public sealed class VariableSpec
    {
        [JsonPropertyName("name")]
        public string Name { get; set; } = string.Empty;

        [JsonPropertyName("type")]
        public string Type { get; set; } = "Bool";

        [JsonPropertyName("address")]
        public string? Address { get; set; }

        [JsonPropertyName("comment")]
        public string? Comment { get; set; }
    }

    public sealed class NetworkSpec
    {
        [JsonPropertyName("title")]
        public string? Title { get; set; }

        [JsonPropertyName("comment")]
        public string? Comment { get; set; }

        [JsonPropertyName("elements")]
        public List<ElementSpec>? Elements { get; set; }
    }

    public sealed class ElementSpec
    {
        [JsonPropertyName("type")]
        public string Type { get; set; } = "normally_open";

        [JsonPropertyName("operand")]
        public string? Operand { get; set; }

        [JsonPropertyName("timer_instance")]
        public string? TimerInstance { get; set; }

        [JsonPropertyName("preset_time")]
        public string? PresetTime { get; set; }
    }

    public sealed class CartGenResult
    {
        [JsonPropertyName("blockName")]
        public string BlockName { get; set; } = string.Empty;

        [JsonPropertyName("networkCount")]
        public int NetworkCount { get; set; }

        [JsonPropertyName("simaticMlXml")]
        public string SimaticMlXml { get; set; } = string.Empty;

        [JsonPropertyName("ioMapJson")]
        public string IoMapJson { get; set; } = string.Empty;
    }

    /// <summary>
    /// 零外部第三方依赖的 TIA Portal V21 SimaticML LAD FB XML 生成器（迁移并精简自旧 CartGen）。
    /// </summary>
    public static class SimaticMlGenerator
    {
        private static readonly XNamespace InterfaceNs = "http://www.siemens.com/automation/Openness/SW/Interface/v5";
        private static readonly XNamespace FlgNetNs = "http://www.siemens.com/automation/Openness/SW/NetworkSource/FlgNet/v4";
        private static readonly Regex BlockNamePattern = new Regex("^[A-Za-z][A-Za-z0-9]*$", RegexOptions.Compiled);
        private static readonly Regex TimeLiteralPattern = new Regex("^(?:T#|TIME#)(?:\\d+(?:MS|US|NS|D|H|M|S))+$", RegexOptions.Compiled);
        private static readonly HashSet<string> SupportedTypes = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "Bool", "Int", "Real", "Word"
        };

        private static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
            WriteIndented = true,
        };

        public static CartGenResult GenerateFromJson(string ladderSpecJson)
        {
            if (string.IsNullOrWhiteSpace(ladderSpecJson))
                throw new InvalidDataException("LadderSpec JSON 不能为空");

            var spec = JsonSerializer.Deserialize<LadderSpec>(ladderSpecJson, JsonOptions)
                ?? throw new InvalidDataException("LadderSpec 解析为空");

            return Generate(spec);
        }

        public static CartGenResult Generate(LadderSpec spec)
        {
            ValidateSpec(spec);

            var sections = new XElement(InterfaceNs + "Sections",
                BuildSection("Input", spec.Interface!.Inputs),
                BuildSection("Output", spec.Interface.Outputs),
                BuildSection("Static", spec.Interface.Local)
            );

            var objectList = new XElement("ObjectList");
            int nextObjectId = 5;
            int netCount = 0;

            foreach (var net in spec.Networks!)
            {
                var compileUnit = BuildCompileUnit(net, ref nextObjectId);
                objectList.Add(compileUnit);
                netCount++;
            }

            var doc = new XDocument(
                new XDeclaration("1.0", "utf-8", null),
                new XElement("Document",
                    new XElement("Engineering", new XAttribute("version", "V21")),
                    new XElement("SW.Blocks.FB",
                        new XAttribute("ID", "0"),
                        new XElement("AttributeList",
                            new XElement("HeaderAuthor", "AI-PLC-v2"),
                            new XElement("Interface", sections),
                            new XElement("Name", spec.BlockName),
                            new XElement("Number", spec.BlockNumber),
                            new XElement("ProgrammingLanguage", "LAD"),
                            new XElement("SetENOAutomatically", "true")
                        ),
                        objectList
                    )
                )
            );

            using var sw = new StringWriter();
            doc.Save(sw);

            var ioManifest = new
            {
                blockName = spec.BlockName,
                blockNumber = spec.BlockNumber,
                inputs = spec.Interface.Inputs!.Select(v => new { name = v.Name, type = v.Type, address = v.Address }).ToArray(),
                outputs = spec.Interface.Outputs!.Select(v => new { name = v.Name, type = v.Type, address = v.Address }).ToArray(),
            };

            return new CartGenResult
            {
                BlockName = spec.BlockName,
                NetworkCount = netCount,
                SimaticMlXml = sw.ToString(),
                IoMapJson = JsonSerializer.Serialize(ioManifest, JsonOptions),
            };
        }

        private static XElement BuildSection(string sectionName, List<VariableSpec>? vars)
        {
            var el = new XElement(InterfaceNs + "Section", new XAttribute("Name", sectionName));
            if (vars != null)
            {
                foreach (var v in vars)
                {
                    el.Add(new XElement(InterfaceNs + "Member",
                        new XAttribute("Name", v.Name),
                        new XAttribute("Datatype", NormalizeDataType(v.Type))
                    ));
                }
            }
            return el;
        }

        private static XElement BuildCompileUnit(NetworkSpec net, ref int nextObjectId)
        {
            var unitId = nextObjectId++;
            var partsEl = new XElement(FlgNetNs + "Parts");
            var wiresEl = new XElement(FlgNetNs + "Wires");

            int nextUid = 10000;
            int? prevPartUid = null;
            string prevOutPort = "out";

            foreach (var elem in net.Elements!)
            {
                if (elem.Type == "timer_on_delay" || elem.Type == "timer_off_delay")
                {
                    var partUid = nextUid++;
                    var ptAccessUid = nextUid++;
                    var partName = elem.Type == "timer_on_delay" ? "TON" : "TOF";

                    partsEl.Add(new XElement(FlgNetNs + "Part",
                        new XAttribute("UId", partUid),
                        new XAttribute("Name", partName),
                        new XElement(FlgNetNs + "Instance",
                            new XAttribute("Scope", "GlobalVariable"),
                            new XElement(FlgNetNs + "Component", new XAttribute("Name", elem.TimerInstance!))
                        )
                    ));
                    partsEl.Add(new XElement(FlgNetNs + "Access",
                        new XAttribute("Scope", "LiteralConstant"),
                        new XAttribute("UId", ptAccessUid),
                        new XElement(FlgNetNs + "Constant",
                            new XElement(FlgNetNs + "ConstantType", "Time"),
                            new XElement(FlgNetNs + "ConstantValue", elem.PresetTime!)
                        )
                    ));

                    wiresEl.Add(BuildInputWire(ref nextUid, prevPartUid, prevOutPort, partUid, "IN"));
                    wiresEl.Add(new XElement(FlgNetNs + "Wire",
                        new XAttribute("UId", nextUid++),
                        new XElement(FlgNetNs + "IdentCon", new XAttribute("UId", ptAccessUid)),
                        new XElement(FlgNetNs + "NameCon", new XAttribute("UId", partUid), new XAttribute("Name", "PT"))
                    ));

                    prevPartUid = partUid;
                    prevOutPort = "Q";
                    continue;
                }

                var uid = nextUid++;
                var accessUid = nextUid++;
                var partEl = CreateBooleanPart(uid, elem.Type);
                partsEl.Add(partEl);
                partsEl.Add(new XElement(FlgNetNs + "Access",
                    new XAttribute("Scope", "LocalVariable"),
                    new XAttribute("UId", accessUid),
                    new XElement(FlgNetNs + "Symbol",
                        new XElement(FlgNetNs + "Component", new XAttribute("Name", elem.Operand!))
                    )
                ));

                wiresEl.Add(new XElement(FlgNetNs + "Wire",
                    new XAttribute("UId", nextUid++),
                    new XElement(FlgNetNs + "IdentCon", new XAttribute("UId", accessUid)),
                    new XElement(FlgNetNs + "NameCon", new XAttribute("UId", uid), new XAttribute("Name", "operand"))
                ));
                wiresEl.Add(BuildInputWire(ref nextUid, prevPartUid, prevOutPort, uid, "in"));

                prevPartUid = uid;
                prevOutPort = "out";
            }

            var titleId = nextObjectId++;
            var titleItemId = nextObjectId++;
            var commentId = nextObjectId++;
            var commentItemId = nextObjectId++;

            return new XElement("SW.Blocks.CompileUnit",
                new XAttribute("ID", unitId.ToString("X")),
                new XAttribute("CompositionName", "CompileUnits"),
                new XElement("AttributeList",
                    new XElement("NetworkSource",
                        new XElement(FlgNetNs + "FlgNet", partsEl, wiresEl)
                    ),
                    new XElement("ProgrammingLanguage", "LAD")
                ),
                new XElement("ObjectList",
                    BuildMultilingual("Title", titleId, titleItemId, net.Title ?? string.Empty),
                    BuildMultilingual("Comment", commentId, commentItemId, net.Comment ?? string.Empty)
                )
            );
        }

        private static XElement BuildInputWire(ref int nextUid, int? prevPartUid, string prevOutPort, int targetUid, string targetInPort)
        {
            var srcEl = prevPartUid == null
                ? new XElement(FlgNetNs + "Powerrail")
                : new XElement(FlgNetNs + "NameCon", new XAttribute("UId", prevPartUid.Value), new XAttribute("Name", prevOutPort));

            return new XElement(FlgNetNs + "Wire",
                new XAttribute("UId", nextUid++),
                srcEl,
                new XElement(FlgNetNs + "NameCon", new XAttribute("UId", targetUid), new XAttribute("Name", targetInPort))
            );
        }

        private static XElement CreateBooleanPart(int uid, string elementType)
        {
            switch (elementType)
            {
                case "normally_open":
                    return new XElement(FlgNetNs + "Part", new XAttribute("UId", uid), new XAttribute("Name", "Contact"));
                case "normally_closed":
                    return new XElement(FlgNetNs + "Part",
                        new XAttribute("UId", uid),
                        new XAttribute("Name", "Contact"),
                        new XElement(FlgNetNs + "Negated", new XAttribute("Name", "operand")));
                case "coil":
                    return new XElement(FlgNetNs + "Part", new XAttribute("UId", uid), new XAttribute("Name", "Coil"));
                case "coil_set":
                    return new XElement(FlgNetNs + "Part", new XAttribute("UId", uid), new XAttribute("Name", "SCoil"));
                case "coil_reset":
                    return new XElement(FlgNetNs + "Part", new XAttribute("UId", uid), new XAttribute("Name", "RCoil"));
                default:
                    throw new InvalidDataException($"不支持的 LAD 元件类型: {elementType}");
            }
        }

        private static XElement BuildMultilingual(string compositionName, int containerId, int itemId, string text)
        {
            return new XElement("MultilingualText",
                new XAttribute("ID", containerId.ToString("X")),
                new XAttribute("CompositionName", compositionName),
                new XElement("ObjectList",
                    new XElement("MultilingualTextItem",
                        new XAttribute("ID", itemId.ToString("X")),
                        new XAttribute("CompositionName", "Items"),
                        new XElement("AttributeList",
                            new XElement("Culture", "zh-CN"),
                            new XElement("Text", text)
                        )
                    )
                )
            );
        }

        public static void ValidateSpec(LadderSpec spec)
        {
            if (spec == null)
                throw new InvalidDataException("LadderSpec 不能为空");
            if (string.IsNullOrWhiteSpace(spec.BlockName) || !BlockNamePattern.IsMatch(spec.BlockName))
                throw new InvalidDataException($"blockName 格式无效（须匹配 ^[A-Za-z][A-Za-z0-9]*$）: {spec.BlockName}");
            if (spec.BlockNumber < 1 || spec.BlockNumber > 9999)
                throw new InvalidDataException($"blockNumber 必须在 1..9999 范围内: {spec.BlockNumber}");
            if (spec.Interface?.Inputs == null || spec.Interface.Outputs == null)
                throw new InvalidDataException("LadderSpec 缺少 interface.inputs 或 interface.outputs");
            if (spec.Networks == null || spec.Networks.Count == 0)
                throw new InvalidDataException("LadderSpec 缺少 networks");

            var variables = new Dictionary<string, VariableSpec>(StringComparer.Ordinal);
            var writableCoilVars = new HashSet<string>(StringComparer.Ordinal);
            AddVariables(spec.Interface.Inputs, variables, requireAddress: true, writableCoilVars: null);
            AddVariables(spec.Interface.Outputs, variables, requireAddress: true, writableCoilVars: writableCoilVars);
            AddVariables(spec.Interface.Local ?? new List<VariableSpec>(), variables, requireAddress: false, writableCoilVars: writableCoilVars);

            var timerInstances = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var net in spec.Networks)
            {
                if (net.Elements == null || net.Elements.Count == 0)
                    throw new InvalidDataException($"网络 '{net.Title ?? "(未命名)"}' 缺少 elements");

                foreach (var elem in net.Elements)
                {
                    if (elem.Type == "timer_on_delay" || elem.Type == "timer_off_delay")
                    {
                        if (string.IsNullOrWhiteSpace(elem.TimerInstance) || string.IsNullOrWhiteSpace(elem.PresetTime))
                            throw new InvalidDataException("定时器缺少 timer_instance 或 preset_time");
                        if (!TimeLiteralPattern.IsMatch(elem.PresetTime!))
                            throw new InvalidDataException($"定时器 preset_time 格式无效: {elem.PresetTime}");
                        if (!timerInstances.Add(elem.TimerInstance!))
                            throw new InvalidDataException($"定时器实例重复: {elem.TimerInstance}");
                        if (!string.IsNullOrEmpty(elem.Operand))
                            throw new InvalidDataException("定时器不得携带会被忽略的 operand");
                        continue;
                    }

                    if (elem.Type != "normally_open" && elem.Type != "normally_closed" &&
                        elem.Type != "coil" && elem.Type != "coil_set" && elem.Type != "coil_reset")
                    {
                        throw new InvalidDataException($"不支持的 LAD 元件类型: {elem.Type}");
                    }
                    if (string.IsNullOrWhiteSpace(elem.Operand) || !variables.TryGetValue(elem.Operand!, out var variable))
                        throw new InvalidDataException($"引用了未声明变量: {elem.Operand ?? "(空)"}");
                    if (!string.Equals(variable.Type, "Bool", StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException($"布尔 LAD 元件引用了非 Bool 变量: {elem.Operand}");
                    if ((elem.Type == "coil" || elem.Type == "coil_set" || elem.Type == "coil_reset") &&
                        !writableCoilVars.Contains(elem.Operand!))
                    {
                        throw new InvalidDataException($"线圈不能驱动输入变量: {elem.Operand}");
                    }
                }
            }
        }

        private static void AddVariables(
            IEnumerable<VariableSpec> source,
            Dictionary<string, VariableSpec> variables,
            bool requireAddress,
            HashSet<string>? writableCoilVars)
        {
            foreach (var v in source)
            {
                if (string.IsNullOrWhiteSpace(v.Name))
                    throw new InvalidDataException("接口变量缺少名称");
                if (requireAddress && string.IsNullOrWhiteSpace(v.Address))
                    throw new InvalidDataException($"I/O 变量缺少物理地址映射: {v.Name}");
                if (!SupportedTypes.Contains(v.Type ?? string.Empty))
                    throw new InvalidDataException($"不支持的数据类型: {v.Type}");
                if (variables.ContainsKey(v.Name))
                    throw new InvalidDataException($"接口变量名重复: {v.Name}");
                variables[v.Name] = v;
                writableCoilVars?.Add(v.Name);
            }
        }

        private static string NormalizeDataType(string t)
        {
            switch ((t ?? string.Empty).Trim().ToUpperInvariant())
            {
                case "BOOL":
                case "BOOLEAN":
                    return "Bool";
                case "INT":
                    return "Int";
                case "REAL":
                    return "Real";
                case "WORD":
                    return "Word";
                default:
                    throw new InvalidDataException($"不支持的数据类型: {t}");
            }
        }
    }
}
