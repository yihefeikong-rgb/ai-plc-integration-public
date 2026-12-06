using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace TiaMcp.Contracts
{
    /// <summary>
    /// Fail-Safe（F-Block）与安全标签绝对禁写守卫（参考 Herzog / BetterTIA）。
    /// </summary>
    public static class FailSafeGuard
    {
        private static readonly string[] ForbiddenBlockPrefixes =
        {
            "F_", "F-", "FAILSAFE", "SAFETY_", "SAFE_", "S_ESTOP"
        };

        private static readonly string[] ForbiddenNameTokens =
        {
            "ESTOP", "E_STOP", "EMERGENCY", "SAFETY", "SAFE_", "F_CPU", "FAILSAFE"
        };

        private static readonly HashSet<string> FailSafeLanguages = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "F_LAD", "F_FBD", "F_STL", "F_DB", "F_CALL", "F_OB", "F_FB", "F_FC"
        };

        public static bool IsFailSafeBlock(string? blockName, string? programmingLanguage = null, bool? explicitFailSafeFlag = null)
        {
            if (explicitFailSafeFlag == true)
                return true;

            if (!string.IsNullOrWhiteSpace(programmingLanguage) && FailSafeLanguages.Contains(programmingLanguage!.Trim()))
                return true;

            if (string.IsNullOrWhiteSpace(blockName))
                return false;

            var upper = blockName!.Trim().ToUpperInvariant();
            if (ForbiddenBlockPrefixes.Any(prefix => upper.StartsWith(prefix, StringComparison.Ordinal)))
                return true;

            return ForbiddenNameTokens.Any(token => upper.Contains(token));
        }

        public static bool IsForbiddenTag(string? tagName)
        {
            if (string.IsNullOrWhiteSpace(tagName))
                return true; // fail-closed
            var upper = tagName!.Trim().ToUpperInvariant();
            return ForbiddenNameTokens.Any(token => upper.Contains(token));
        }
    }

    /// <summary>
    /// 写入前内容哈希防并发覆盖检查（BetterTIA Optimistic Lock）。
    /// </summary>
    public static class OptimisticLockGuard
    {
        public static string ComputeContentHash(string? content)
        {
            var normalized = (content ?? string.Empty).Replace("\r\n", "\n");
            using (var sha = SHA256.Create())
            {
                var bytes = sha.ComputeHash(Encoding.UTF8.GetBytes(normalized));
                var sb = new StringBuilder(bytes.Length * 2);
                foreach (var b in bytes)
                    sb.Append(b.ToString("x2"));
                return sb.ToString();
            }
        }

        public static (bool Ok, string? Error) Verify(string? expectedHash, string? currentContent)
        {
            if (string.IsNullOrWhiteSpace(expectedHash))
                return (true, null);

            var actual = ComputeContentHash(currentContent);
            if (!string.Equals(expectedHash!.Trim(), actual, StringComparison.OrdinalIgnoreCase))
            {
                return (
                    false,
                    $"乐观锁哈希冲突（检测到并发修改）: 期望 {expectedHash}, 实际 {actual}"
                );
            }
            return (true, null);
        }
    }

    /// <summary>
    /// 受控目标与输入参数校验器（合并旧 TiaWorker CommandValidator + 目标防漂移）。
    /// </summary>
    public static class CommandValidator
    {
        public const string ApprovedTiaVersion = "V21";
        public const string ApprovedProjectFileName = "demo_V21.ap21";
        public const string ApprovedDeviceName = "S7-1500/ET200MP station_1";
        public const string ApprovedTargetIp = "192.168.0.1";

        private static readonly Regex BlockNameRegex = new Regex("^[A-Za-z][A-Za-z0-9_]*$", RegexOptions.Compiled);
        private static readonly Regex LogicalAddressRegex = new Regex("^%[IQM](?:(?:[BWD]\\d+)|(?:\\d+\\.[0-7]))$", RegexOptions.Compiled | RegexOptions.IgnoreCase);

        public static (bool IsValid, string? Error) ValidateProjectPath(string? projectPath, string? configuredProjectPath = null)
        {
            if (string.IsNullOrWhiteSpace(projectPath))
                return (false, "ProjectPath is required");

            var trimmed = projectPath!.Trim();
            if (trimmed.IndexOfAny(Path.GetInvalidPathChars()) >= 0)
                return (false, "ProjectPath contains invalid characters");

            if (!trimmed.EndsWith(".ap21", StringComparison.OrdinalIgnoreCase))
                return (false, "仅允许操作 TIA Portal V21 工程（.ap21）");

            if (!string.IsNullOrWhiteSpace(configuredProjectPath))
            {
                var expectedNorm = NormalizePath(configuredProjectPath!);
                var actualNorm = NormalizePath(trimmed);
                if (!string.Equals(expectedNorm, actualNorm, StringComparison.OrdinalIgnoreCase))
                {
                    return (false, $"目标工程路径漂移被拒绝: {trimmed} != {configuredProjectPath}");
                }
            }

            return (true, null);
        }

        public static (bool IsValid, string? Error) ValidateBlockName(string? blockName)
        {
            if (string.IsNullOrWhiteSpace(blockName))
                return (false, "BlockName is required");
            if (!BlockNameRegex.IsMatch(blockName!.Trim()))
                return (false, $"非法块名（须字母开头且仅含字母数字下划线）: {blockName}");
            return (true, null);
        }

        public static (bool IsValid, string? Error) ValidateLogicalAddress(string? logicalAddress)
        {
            if (string.IsNullOrWhiteSpace(logicalAddress))
                return (false, "LogicalAddress is required");
            if (!LogicalAddressRegex.IsMatch(logicalAddress!.Trim()))
                return (false, $"非法 PLC 逻辑地址: {logicalAddress}");
            return (true, null);
        }

        public static (bool IsValid, string? Error) ValidateTargetIp(string? targetIp)
        {
            if (string.IsNullOrWhiteSpace(targetIp))
                return (true, null);
            var parts = targetIp!.Split('.');
            if (parts.Length != 4)
                return (false, $"Invalid IP address format: {targetIp}");
            foreach (var part in parts)
            {
                if (!int.TryParse(part, out var num) || num < 0 || num > 255)
                    return (false, $"Invalid IP address component: {part}");
            }
            return (true, null);
        }

        public static (bool IsValid, string? Error) ValidateTimeout(int timeoutSec)
        {
            if (timeoutSec < 0)
                return (false, "Timeout must be non-negative");
            if (timeoutSec > 3600)
                return (false, "Timeout must not exceed 3600 seconds");
            return (true, null);
        }

        public static string ApplyLineEdits(string originalContent, IReadOnlyList<BlockLineEdit> edits)
        {
            var normalized = (originalContent ?? string.Empty).Replace("\r\n", "\n");
            var lines = normalized.Split('\n').ToList();

            // 从后往前应用行范围替换，避免行号偏移
            var ordered = edits.OrderByDescending(e => e.StartLine).ToList();
            foreach (var edit in ordered)
            {
                if (edit.StartLine < 1 || edit.EndLine < edit.StartLine || edit.EndLine > lines.Count)
                {
                    throw new ArgumentOutOfRangeException(
                        nameof(edits),
                        $"行编辑范围越界: {edit.StartLine}..{edit.EndLine}（文件共 {lines.Count} 行）"
                    );
                }
                var replacementLines = (edit.NewText ?? string.Empty).Replace("\r\n", "\n").Split('\n');
                var removeCount = edit.EndLine - edit.StartLine + 1;
                lines.RemoveRange(edit.StartLine - 1, removeCount);
                lines.InsertRange(edit.StartLine - 1, replacementLines);
            }

            return string.Join("\n", lines);
        }

        private static string NormalizePath(string path)
        {
            return path.Trim().Replace('/', '\\').TrimEnd('\\');
        }
    }

    /// <summary>
    /// 保留自旧 TiaWorker/DownloadInterfaceSelector.cs 的 PLCSIM 接口筛选排序策略。
    /// </summary>
    public static class DownloadInterfaceSelector
    {
        public static IReadOnlyList<T> FilterAndOrder<T>(
            IEnumerable<T> interfaces,
            Func<T, string> nameSelector)
        {
            if (interfaces == null) throw new ArgumentNullException(nameof(interfaces));
            if (nameSelector == null) throw new ArgumentNullException(nameof(nameSelector));

            return interfaces
                .Where(item => IsPlcsim(nameSelector(item)))
                .OrderBy(item => IsSoftbus(nameSelector(item)) ? 0 : 1)
                .ToArray();
        }

        private static bool IsPlcsim(string? name) =>
            (name ?? string.Empty).IndexOf("PLCSIM", StringComparison.OrdinalIgnoreCase) >= 0;

        private static bool IsSoftbus(string? name)
        {
            var text = name ?? string.Empty;
            return text.IndexOf("Ethernet", StringComparison.OrdinalIgnoreCase) < 0 &&
                   text.IndexOf("Virtual", StringComparison.OrdinalIgnoreCase) < 0;
        }
    }

    /// <summary>
    /// 自动生成 MasterIO + MasterIO_DB + Main (OB1) 合并 SCL（解决旧仓库 T-006）。
    /// </summary>
    public static class Ob1SclGenerator
    {
        public static string GenerateCombinedScl(IReadOnlyList<string> fbNames)
        {
            if (fbNames == null || fbNames.Count == 0)
                throw new ArgumentException("至少需要指定一个 FB 名称", nameof(fbNames));

            var cleanNames = fbNames
                .Select(n => (n ?? string.Empty).Trim())
                .Where(n => !string.IsNullOrEmpty(n))
                .Distinct(StringComparer.OrdinalIgnoreCase)
                .ToList();

            if (cleanNames.Count == 0)
                throw new ArgumentException("至少需要指定一个有效 FB 名称", nameof(fbNames));

            foreach (var fb in cleanNames)
            {
                var (valid, err) = CommandValidator.ValidateBlockName(fb);
                if (!valid)
                    throw new ArgumentException(err, nameof(fbNames));
                if (FailSafeGuard.IsFailSafeBlock(fb))
                    throw new InvalidOperationException($"禁止通过 OB1 挂载 Fail-Safe 块: {fb}");
            }

            var comment = string.Join(", ", cleanNames.Select(n => n.StartsWith("IO_Map_", StringComparison.Ordinal) ? n.Substring("IO_Map_".Length) : n));
            var declarations = new List<string>();
            var calls = new List<string>();

            foreach (var fb in cleanNames)
            {
                var instName = fb.StartsWith("IO_Map_", StringComparison.Ordinal)
                    ? "ioMap_" + fb.Substring("IO_Map_".Length)
                    : "inst_" + fb;
                declarations.Add($"    {instName} : \"{fb}\";");
                calls.Add($"    #{instName}();");
            }

            var sb = new StringBuilder();
            sb.AppendLine("// Auto-generated by tia-mcp (tia_ob1_wire_fb)");
            sb.AppendLine($"// Wired FBs ({cleanNames.Count}): {comment}");
            sb.AppendLine();
            sb.AppendLine("FUNCTION_BLOCK \"MasterIO\"");
            sb.AppendLine($"TITLE = Master IO Mapping - {comment}");
            sb.AppendLine("{ S7_Optimized_Access := 'TRUE' }");
            sb.AppendLine("VERSION : 0.1");
            sb.AppendLine();
            sb.AppendLine("VAR");
            foreach (var decl in declarations)
                sb.AppendLine(decl);
            sb.AppendLine("END_VAR");
            sb.AppendLine();
            sb.AppendLine("BEGIN");
            foreach (var call in calls)
                sb.AppendLine(call);
            sb.AppendLine("END_FUNCTION_BLOCK");
            sb.AppendLine();
            sb.AppendLine("DATA_BLOCK \"MasterIO_DB\"");
            sb.AppendLine("TITLE = Instance DB for MasterIO");
            sb.AppendLine("{ S7_Optimized_Access := 'TRUE' }");
            sb.AppendLine("VERSION : 0.1");
            sb.AppendLine("  \"MasterIO\"");
            sb.AppendLine("BEGIN");
            sb.AppendLine("END_DATA_BLOCK");
            sb.AppendLine();
            sb.AppendLine("ORGANIZATION_BLOCK \"Main\"");
            sb.AppendLine($"TITLE = Main Program Sweep (Cycle) - {comment}");
            sb.AppendLine("{ S7_Optimized_Access := 'TRUE' }");
            sb.AppendLine("VERSION : 0.1");
            sb.AppendLine();
            sb.AppendLine("VAR_TEMP");
            sb.AppendLine("    OB1_EV_CLASS : Byte;");
            sb.AppendLine("    OB1_SCAN_1 : Byte;");
            sb.AppendLine("    OB1_PRIORITY : Byte;");
            sb.AppendLine("    OB1_OB_NUMBR : Byte;");
            sb.AppendLine("    OB1_RESERVED_1 : Byte;");
            sb.AppendLine("    OB1_RESERVED_2 : Byte;");
            sb.AppendLine("    OB1_PREV_CYCLE : Int;");
            sb.AppendLine("    OB1_MIN_CYCLE : Int;");
            sb.AppendLine("    OB1_MAX_CYCLE : Int;");
            sb.AppendLine("END_VAR");
            sb.AppendLine();
            sb.AppendLine("BEGIN");
            sb.AppendLine("    \"MasterIO_DB\"();");
            sb.AppendLine("END_ORGANIZATION_BLOCK");
            return sb.ToString();
        }
    }
}
