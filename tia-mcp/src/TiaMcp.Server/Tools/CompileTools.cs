using System;
using TiaMcp.Contracts;
using TiaMcp.Server.Openness;

namespace TiaMcp.Server.Tools
{
    public sealed class CompileTools
    {
        private readonly ITiaSession _session;
        private readonly CliOptions _options;

        public CompileTools(ITiaSession session, CliOptions options)
        {
            _session = session;
            _options = options;
        }

        public CompileReport Check(string? projectPath)
        {
            var resolved = !string.IsNullOrWhiteSpace(projectPath)
                ? projectPath!.Trim()
                : (!string.IsNullOrWhiteSpace(_options.ProjectPath)
                    ? _options.ProjectPath!
                    : (_options.FakeSession ? CommandValidator.ApprovedProjectFileName : string.Empty));
            var (ok, err) = CommandValidator.ValidateProjectPath(resolved, _options.ProjectPath);
            if (!ok)
                throw new ArgumentException(err);
            return _session.Compile(resolved);
        }
    }
}
