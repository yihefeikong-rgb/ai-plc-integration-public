using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using TiaMcp.Contracts;
using TiaMcp.Server;
using TiaMcp.Server.Mcp;
using Xunit;

namespace TiaMcp.Tests
{
    public sealed class McpToolRegistryAndContractTests
    {
        private static string FindRepoRoot()
        {
            var dir = new DirectoryInfo(AppContext.BaseDirectory);
            while (dir != null)
            {
                if (Directory.Exists(Path.Combine(dir.FullName, "contracts")) &&
                    Directory.Exists(Path.Combine(dir.FullName, "config")))
                {
                    return dir.FullName;
                }
                dir = dir.Parent;
            }
            throw new DirectoryNotFoundException("Unable to locate repository root containing contracts/");
        }

        [Fact]
        public void DefaultMode_RegistersOnlyReadOnlyTools_AndBlocksWriteInvocation()
        {
            var tmpDir = Path.Combine(Path.GetTempPath(), $"tiamcp_test_{Guid.NewGuid():N}");
            var options = CliOptions.Parse(new[] { "--project-path", "demo_V21.ap21", "--snapshot-dir", tmpDir });
            var registry = new McpToolRegistry(options, new FakeTiaSession(), new SnapshotManager(tmpDir));

            Assert.False(options.AllowWrite);
            var tools = registry.ListTools();
            var names = tools.Select(t => t.Name).ToHashSet(StringComparer.Ordinal);

            Assert.Equal(4, tools.Count);
            Assert.Contains("tia_project_inspect", names);
            Assert.Contains("tia_plc_read", names);
            Assert.Contains("tia_compile_check", names);
            Assert.Contains("tia_ladder_generate_xml", names);

            Assert.DoesNotContain("tia_block_write", names);
            Assert.DoesNotContain("tia_tag_write", names);
            Assert.DoesNotContain("tia_ob1_wire_fb", names);
            Assert.DoesNotContain("tia_project_save_or_archive", names);
            Assert.DoesNotContain("tia_undo", names);

            foreach (var tool in tools)
            {
                Assert.True(tool.Annotations.ReadOnlyHint);
                Assert.False(tool.Annotations.DestructiveHint);
            }

            Assert.Throws<KeyNotFoundException>(() => registry.Invoke("tia_block_write", null));
        }

        [Fact]
        public void AllowWriteMode_MatchesToolAnnotationsContractExactly()
        {
            var repoRoot = FindRepoRoot();
            var contractPath = Path.Combine(repoRoot, "contracts", "tool_annotations.json");
            using var doc = JsonDocument.Parse(File.ReadAllText(contractPath));
            var contractTools = doc.RootElement
                .GetProperty("servers")
                .GetProperty("tia-mcp")
                .GetProperty("tools");

            var tmpDir = Path.Combine(Path.GetTempPath(), $"tiamcp_test_{Guid.NewGuid():N}");
            var options = CliOptions.Parse(new[] { "--allow-write", "--project-path", "demo_V21.ap21", "--snapshot-dir", tmpDir });
            var registry = new McpToolRegistry(options, new FakeTiaSession(), new SnapshotManager(tmpDir));
            var registered = registry.ListTools().ToDictionary(t => t.Name, StringComparer.Ordinal);

            var expectedNames = new HashSet<string>(StringComparer.Ordinal);
            foreach (var prop in contractTools.EnumerateObject())
            {
                expectedNames.Add(prop.Name);
                Assert.True(registered.ContainsKey(prop.Name), $"缺少工具: {prop.Name}");

                var ann = registered[prop.Name].Annotations;
                var expectedAnn = prop.Value.GetProperty("annotations");
                Assert.Equal(expectedAnn.GetProperty("readOnlyHint").GetBoolean(), ann.ReadOnlyHint);
                Assert.Equal(expectedAnn.GetProperty("destructiveHint").GetBoolean(), ann.DestructiveHint);
                Assert.Equal(expectedAnn.GetProperty("idempotentHint").GetBoolean(), ann.IdempotentHint);
                Assert.Equal(expectedAnn.GetProperty("openWorldHint").GetBoolean(), ann.OpenWorldHint);
            }

            Assert.Equal(expectedNames.Count, registered.Count);
        }

        [Fact]
        public void JsonRpcProtocol_InitializePingAndToolsListWork()
        {
            var tmpDir = Path.Combine(Path.GetTempPath(), $"tiamcp_test_{Guid.NewGuid():N}");
            var options = CliOptions.Parse(new[] { "--project-path", "demo_V21.ap21", "--snapshot-dir", tmpDir });
            var registry = new McpToolRegistry(options, new FakeTiaSession(), new SnapshotManager(tmpDir));
            var server = new McpProtocolServer(registry);

            var initResp = server.HandleMessage("{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{}}");
            Assert.NotNull(initResp);
            using (var initDoc = JsonDocument.Parse(initResp!))
            {
                Assert.Equal("tia-mcp", initDoc.RootElement.GetProperty("result").GetProperty("serverInfo").GetProperty("name").GetString());
            }

            var listResp = server.HandleMessage("{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\"}");
            Assert.NotNull(listResp);
            using (var listDoc = JsonDocument.Parse(listResp!))
            {
                var toolsArr = listDoc.RootElement.GetProperty("result").GetProperty("tools");
                Assert.Equal(4, toolsArr.GetArrayLength());
            }

            var callResp = server.HandleMessage("{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"tia_project_inspect\",\"arguments\":{}}}");
            Assert.NotNull(callResp);
            using (var callDoc = JsonDocument.Parse(callResp!))
            {
                Assert.False(callDoc.RootElement.GetProperty("result").GetProperty("isError").GetBoolean());
                Assert.True(callDoc.RootElement.GetProperty("result").GetProperty("structuredContent").GetProperty("readOnlyMode").GetBoolean());
            }
        }
    }
}
