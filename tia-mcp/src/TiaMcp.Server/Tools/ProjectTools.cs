using System;
using TiaMcp.Contracts;
using TiaMcp.Server.Openness;

namespace TiaMcp.Server.Tools
{
    public sealed class ProjectTools
    {
        private readonly ITiaSession _session;
        private readonly CliOptions _options;

        public ProjectTools(ITiaSession session, CliOptions options)
        {
            _session = session;
            _options = options;
        }

        public ProjectInspectResult Inspect(string? projectPath)
        {
            var resolved = ResolveProjectPath(projectPath);
            var (ok, err) = CommandValidator.ValidateProjectPath(resolved, _options.ProjectPath);
            if (!ok)
                throw new ArgumentException(err);
            return _session.InspectProject(resolved, readOnlyMode: !_options.AllowWrite);
        }

        public SaveOrArchiveResult SaveOrArchive(string? projectPath, string action, string? archiveDir)
        {
            var resolved = ResolveProjectPath(projectPath);
            var (ok, err) = CommandValidator.ValidateProjectPath(resolved, _options.ProjectPath);
            if (!ok)
            {
                return new SaveOrArchiveResult
                {
                    Ok = false,
                    Action = action,
                    Error = new ErrorModel { Code = "INVALID_PROJECT_PATH", Message = err! },
                };
            }
            return _session.SaveOrArchive(resolved, action, archiveDir);
        }

        private string ResolveProjectPath(string? overridePath)
        {
            if (!string.IsNullOrWhiteSpace(overridePath))
                return overridePath!.Trim();
            if (!string.IsNullOrWhiteSpace(_options.ProjectPath))
                return _options.ProjectPath!;
            return _options.FakeSession ? CommandValidator.ApprovedProjectFileName : string.Empty;
        }
    }
}
