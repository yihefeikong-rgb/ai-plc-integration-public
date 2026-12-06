using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using TiaMcp.Contracts;

namespace TiaMcp.Server
{
    /// <summary>
    /// --doctor 只读环境诊断器（不启动 TIA Portal GUI，不修改任何项目文件）。
    /// </summary>
    public static class DoctorRunner
    {
        public static DoctorReport Run(CliOptions options)
        {
            var checks = new List<DoctorCheckItem>();

            // 1. 64 位进程检查（TIA V21 Openness 硬要求 x64）
            checks.Add(new DoctorCheckItem
            {
                Name = "process_architecture",
                Ok = Environment.Is64BitProcess,
                Detail = Environment.Is64BitProcess
                    ? $"64-bit ({RuntimeInformation.ProcessArchitecture}), {RuntimeInformation.FrameworkDescription}"
                    : $"检测到 32 位进程，TIA Portal V21 Openness 需要 x64",
            });

            // 2. TIA V21 安装目录与 Openness DLL 检查（零硬编码本机非标路径）
            var installDir = ResolveInstallDir(options.TiaInstallDir);
            var baseDll = installDir != null
                ? Path.Combine(installDir, "PublicAPI", "V21", "net48", "Siemens.Engineering.Base.dll")
                : null;
            var step7Dll = installDir != null
                ? Path.Combine(installDir, "PublicAPI", "V21", "net48", "Siemens.Engineering.Step7.dll")
                : null;
            var dllsFound = baseDll != null && File.Exists(baseDll) && step7Dll != null && File.Exists(step7Dll);

            checks.Add(new DoctorCheckItem
            {
                Name = "tia_v21_openness_dlls",
                Ok = dllsFound,
                Detail = dllsFound
                    ? $"已找到 TIA V21 Openness DLL: {Path.GetDirectoryName(baseDll)}"
                    : "未找到 TIA V21 Openness DLL（请设置 TIA_INSTALL_DIR 或传入 --tia-install-dir）",
            });

            // 3. Openness 编译期绑定状态
#if HAS_TIA_OPENNESS
            const bool compiledWithOpenness = true;
#else
            const bool compiledWithOpenness = false;
#endif
            checks.Add(new DoctorCheckItem
            {
                Name = "openness_binding_mode",
                Ok = true,
                Detail = compiledWithOpenness
                    ? "当前二进制已静态链接 TIA Portal V21 Openness (net48)"
                    : "当前二进制处于离线/无 Openness 编译模式（使用 -p:TiaInstallDir=... 构建 net48 以启用真机 Openness）",
            });

            // 4. 预设工程路径契约校验
            if (!string.IsNullOrWhiteSpace(options.ProjectPath))
            {
                var (valid, err) = CommandValidator.ValidateProjectPath(options.ProjectPath);
                var exists = valid && File.Exists(options.ProjectPath);
                checks.Add(new DoctorCheckItem
                {
                    Name = "project_path",
                    Ok = valid && exists,
                    Detail = !valid
                        ? (err ?? "工程路径无效")
                        : (exists ? $"工程文件存在: {options.ProjectPath}" : $"工程路径格式有效但文件不存在: {options.ProjectPath}"),
                });
            }
            else
            {
                checks.Add(new DoctorCheckItem
                {
                    Name = "project_path",
                    Ok = true,
                    Detail = "未预设 --project-path / TIA_PROJECT_PATH（调用工具时按参数校验）",
                });
            }

            // 5. 快照目录检查
            var snapshotOk = true;
            var snapshotDetail = $"快照目录: {Path.GetFullPath(options.SnapshotDir)}";
            try
            {
                var parent = Path.GetDirectoryName(Path.GetFullPath(options.SnapshotDir));
                if (!string.IsNullOrEmpty(parent) && !Directory.Exists(parent))
                {
                    snapshotDetail += "（父目录尚未创建，首次写快照时自动建立）";
                }
            }
            catch (Exception ex)
            {
                snapshotOk = false;
                snapshotDetail = $"快照目录路径无效: {ex.Message}";
            }
            checks.Add(new DoctorCheckItem
            {
                Name = "snapshot_directory",
                Ok = snapshotOk,
                Detail = snapshotDetail,
            });

            // 6. 写闸门状态
            checks.Add(new DoctorCheckItem
            {
                Name = "write_gate",
                Ok = true,
                Detail = options.AllowWrite
                    ? "已显式启用 --allow-write（注册 4 个只读 + 5 个受保护 L2 写工具）"
                    : "默认只读模式（仅注册 4 个 L0/L1 工具，未注册任何 L2 写工具）",
            });

            return new DoctorReport
            {
                Ready = Environment.Is64BitProcess && dllsFound && snapshotOk,
                TiaVersion = CommandValidator.ApprovedTiaVersion,
                Runtime = RuntimeInformation.FrameworkDescription,
                Is64BitProcess = Environment.Is64BitProcess,
                AllowWrite = options.AllowWrite,
                Checks = checks,
            };
        }

        public static string? ResolveInstallDir(string? explicitDir)
        {
            var candidates = new List<string?>
            {
                explicitDir,
                Environment.GetEnvironmentVariable("TIA_INSTALL_DIR"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Siemens", "Automation", "Portal V21"),
            };

            foreach (var dir in candidates)
            {
                if (!string.IsNullOrWhiteSpace(dir) && Directory.Exists(dir))
                {
                    var dll = Path.Combine(dir!, "PublicAPI", "V21", "net48", "Siemens.Engineering.Base.dll");
                    if (File.Exists(dll))
                        return dir;
                }
            }

            return !string.IsNullOrWhiteSpace(explicitDir) ? explicitDir : null;
        }
    }
}
