using System;
using System.IO;
using System.Reflection;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using TiaMcp.Contracts;
using TiaMcp.Server.Mcp;
using TiaMcp.Server.Openness;

namespace TiaMcp.Server
{
    public static class Program
    {
        public static int Main(string[] args)
        {
            Console.InputEncoding = new UTF8Encoding(false);
            Console.OutputEncoding = new UTF8Encoding(false);

            CliOptions options;
            try
            {
                options = CliOptions.Parse(args);
            }
            catch (ArgumentException ex)
            {
                Console.Error.WriteLine($"参数错误: {ex.Message}");
                PrintUsage();
                return 2;
            }

            if (options.ShowHelp)
            {
                PrintUsage();
                return 0;
            }

            RegisterOpennessAssemblyResolver(options.TiaInstallDir);

            if (options.Doctor)
            {
                var report = DoctorRunner.Run(options);
                var json = JsonSerializer.Serialize(report, new JsonSerializerOptions
                {
                    PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
                    WriteIndented = true,
                    Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
                });
                Console.Out.WriteLine(json);
                return report.Ready ? 0 : 1;
            }

            ITiaSession session = options.FakeSession
                ? new InMemoryTiaSession(options.DeviceName)
                : new TiaOpennessSession(options.DeviceName, options.AllowHeadless);
            var snapshots = new SnapshotManager(options.SnapshotDir);
            var registry = new McpToolRegistry(options, session, snapshots);
            var server = new McpProtocolServer(registry);

            Console.Error.WriteLine(
                $"[tia-mcp] Started (mode={(options.AllowWrite ? "READ-WRITE" : "READ-ONLY")}, session={(options.FakeSession ? "fake-in-memory" : "openness-v21")}, tools={registry.ListTools().Count})"
            );
            server.RunStdio(Console.In, Console.Out);
            return 0;
        }

        private static void RegisterOpennessAssemblyResolver(string? explicitInstallDir)
        {
            var resolvedDir = DoctorRunner.ResolveInstallDir(explicitInstallDir);
            if (string.IsNullOrWhiteSpace(resolvedDir))
                return;

            var apiDir = Path.Combine(resolvedDir!, "PublicAPI", "V21", "net48");
            if (!Directory.Exists(apiDir))
                return;

            AppDomain.CurrentDomain.AssemblyResolve += (_, eventArgs) =>
            {
                var asmName = new AssemblyName(eventArgs.Name).Name;
                if (string.IsNullOrEmpty(asmName))
                    return null;
                var candidate = Path.Combine(apiDir, asmName + ".dll");
                return File.Exists(candidate) ? Assembly.LoadFrom(candidate) : null;
            };
        }

        private static void PrintUsage()
        {
            Console.Error.WriteLine("AI-PLC v2 Native TIA Portal V21 MCP Server (C#)");
            Console.Error.WriteLine("Usage: TiaMcp.Server.exe [options]");
            Console.Error.WriteLine("  --doctor                   输出 TIA V21 Openness 只读环境诊断 JSON 报告");
            Console.Error.WriteLine("  --allow-write              显式开启 L2 工程写入工具（默认只读，不注册任何写工具）");
            Console.Error.WriteLine("  --fake-session             启用内存仿真 TIA 工程会话（供无 TIA 环境与离线 CI 测试）");
            Console.Error.WriteLine("  --allow-headless           未检测到已打开的 TIA V21 进程时允许无界面冷启动");
            Console.Error.WriteLine("  --project-path <path>      预设唯一受控 TIA V21 工程路径（.ap21）");
            Console.Error.WriteLine("  --snapshot-dir <dir>       指定写前快照与 UndoJournal 持久化目录");
            Console.Error.WriteLine("  --tia-install-dir <dir>    指定 TIA Portal V21 安装目录（覆盖 TIA_INSTALL_DIR）");
            Console.Error.WriteLine("  --device-name <name>       指定 PLC 设备名称（默认 S7-1500/ET200MP station_1）");
        }
    }
}
