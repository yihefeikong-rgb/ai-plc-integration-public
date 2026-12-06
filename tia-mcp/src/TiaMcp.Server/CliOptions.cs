using System;
using System.IO;

namespace TiaMcp.Server
{
    /// <summary>
    /// 命令行预设参数解析（借鉴 heilingbrunner/tiaportal-mcp：默认只读、--allow-write、--doctor、--project-path）。
    /// </summary>
    public sealed class CliOptions
    {
        public bool Doctor { get; set; }
        public bool ShowHelp { get; set; }
        public bool AllowWrite { get; set; }
        public bool FakeSession { get; set; }
        public bool AllowHeadless { get; set; }
        public string? ProjectPath { get; set; }
        public string SnapshotDir { get; set; } = Path.Combine(Directory.GetCurrentDirectory(), ".tia-snapshots");
        public string? TiaInstallDir { get; set; }
        public string DeviceName { get; set; } = "S7-1500/ET200MP station_1";

        public string ResolveProjectPath(string? overridePath)
        {
            if (!string.IsNullOrWhiteSpace(overridePath))
                return overridePath!.Trim();
            if (!string.IsNullOrWhiteSpace(ProjectPath))
                return ProjectPath!;
            return FakeSession ? Contracts.CommandValidator.ApprovedProjectFileName : string.Empty;
        }

        public static CliOptions Parse(string[] args, Func<string, string?>? getEnv = null)
        {
            var env = getEnv ?? Environment.GetEnvironmentVariable;
            var opts = new CliOptions
            {
                ProjectPath = NonEmpty(env("TIA_PROJECT_PATH")),
                TiaInstallDir = NonEmpty(env("TIA_INSTALL_DIR")),
                SnapshotDir = NonEmpty(env("TIA_SNAPSHOT_DIR")) ?? Path.Combine(Directory.GetCurrentDirectory(), ".tia-snapshots"),
                DeviceName = NonEmpty(env("TIA_DEVICE_NAME")) ?? "S7-1500/ET200MP station_1",
            };

            if (args == null)
                return opts;

            for (int i = 0; i < args.Length; i++)
            {
                var arg = args[i];
                switch (arg)
                {
                    case "--doctor":
                        opts.Doctor = true;
                        break;
                    case "--help":
                    case "-h":
                        opts.ShowHelp = true;
                        break;
                    case "--allow-write":
                        opts.AllowWrite = true;
                        break;
                    case "--fake-session":
                        opts.FakeSession = true;
                        break;
                    case "--allow-headless":
                        opts.AllowHeadless = true;
                        break;
                    case "--project-path":
                        opts.ProjectPath = RequireValue(args, ref i, "--project-path");
                        break;
                    case "--snapshot-dir":
                        opts.SnapshotDir = RequireValue(args, ref i, "--snapshot-dir");
                        break;
                    case "--tia-install-dir":
                        opts.TiaInstallDir = RequireValue(args, ref i, "--tia-install-dir");
                        break;
                    case "--device-name":
                        opts.DeviceName = RequireValue(args, ref i, "--device-name");
                        break;
                    default:
                        throw new ArgumentException($"未知命令行参数: {arg}");
                }
            }

            return opts;
        }

        private static string RequireValue(string[] args, ref int index, string flag)
        {
            if (index + 1 >= args.Length || string.IsNullOrWhiteSpace(args[index + 1]))
                throw new ArgumentException($"参数 {flag} 缺少值");
            index++;
            return args[index].Trim();
        }

        private static string? NonEmpty(string? value) =>
            string.IsNullOrWhiteSpace(value) ? null : value!.Trim();
    }
}
