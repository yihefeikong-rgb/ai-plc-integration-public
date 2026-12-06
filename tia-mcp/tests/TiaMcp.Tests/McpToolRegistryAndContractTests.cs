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

            Assert.Equal(5, tools.Count);
            Assert.Contains("tia_project_inspect", names);
            Assert.Contains("tia_plc_read", names);
            Assert.Contains("tia_compile_check", names);
            Assert.Contains("tia_ladder_generate_xml", names);
            Assert.Contains("tia_snapshot_list", names);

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
                Assert.Equal(5, toolsArr.GetArrayLength());
            }

            var callResp = server.HandleMessage("{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"tia_project_inspect\",\"arguments\":{}}}");
            Assert.NotNull(callResp);
            using (var callDoc = JsonDocument.Parse(callResp!))
            {
                Assert.False(callDoc.RootElement.GetProperty("result").GetProperty("isError").GetBoolean());
                Assert.True(callDoc.RootElement.GetProperty("result").GetProperty("structuredContent").GetProperty("readOnlyMode").GetBoolean());
            }
        }

        [Fact]
        public void CliOptions_ParsesFakeSessionAndAllowHeadlessFlags()
        {
            var defaults = CliOptions.Parse(Array.Empty<string>(), _ => null);
            Assert.False(defaults.FakeSession);
            Assert.False(defaults.AllowHeadless);
            Assert.False(defaults.AllowWrite);

            var parsed = CliOptions.Parse(
                new[] { "--fake-session", "--allow-headless", "--allow-write", "--project-path", "demo_V21.ap21" },
                _ => null
            );
            Assert.True(parsed.FakeSession);
            Assert.True(parsed.AllowHeadless);
            Assert.True(parsed.AllowWrite);
            Assert.Equal("demo_V21.ap21", parsed.ProjectPath);

            Assert.Throws<ArgumentException>(() => CliOptions.Parse(new[] { "--unknown-flag" }, _ => null));
        }

        [Fact]
        public void InMemoryTiaSession_ProvidesSeededProjectAndSimulatesCompileRollback()
        {
            var tmpDir = Path.Combine(Path.GetTempPath(), $"tiamcp_inmem_{Guid.NewGuid():N}");
            var options = CliOptions.Parse(new[] { "--fake-session", "--allow-write", "--snapshot-dir", tmpDir }, _ => null);
            var session = new TiaMcp.Server.Openness.InMemoryTiaSession(options.DeviceName);
            var registry = new McpToolRegistry(options, session, new SnapshotManager(tmpDir));
            var server = new McpProtocolServer(registry);

            // 未指定 projectPath 时，--fake-session 自动回退示例工程 demo_V21.ap21
            var inspectResp = server.HandleMessage("{\"jsonrpc\":\"2.0\",\"id\":10,\"method\":\"tools/call\",\"params\":{\"name\":\"tia_project_inspect\",\"arguments\":{}}}");
            using (var inspectDoc = JsonDocument.Parse(inspectResp!))
            {
                var sc = inspectDoc.RootElement.GetProperty("result").GetProperty("structuredContent");
                Assert.True(sc.GetProperty("connected").GetBoolean());
                Assert.Equal("demo_V21", sc.GetProperty("projectName").GetString());
            }

            // 写入包含语法错误的 SCL → 编译失败并自动回滚
            var badWriteResp = server.HandleMessage(
                "{\"jsonrpc\":\"2.0\",\"id\":11,\"method\":\"tools/call\",\"params\":{\"name\":\"tia_block_write\",\"arguments\":{\"blockName\":\"MotorCtrl_FB\",\"format\":\"scl\",\"content\":\"FUNCTION_BLOCK \\\"MotorCtrl_FB\\\"\\nBEGIN\\nSYNTAX_ERROR\\nEND_FUNCTION_BLOCK\"}}}"
            );
            using (var badDoc = JsonDocument.Parse(badWriteResp!))
            {
                var sc = badDoc.RootElement.GetProperty("result").GetProperty("structuredContent");
                Assert.False(sc.GetProperty("ok").GetBoolean());
                Assert.True(sc.GetProperty("rolledBack").GetBoolean());
            }

            // 写入合法块并挂载到 OB1（包含 TITLE = Instance DB for MasterIO），应编译通过
            var wireResp = server.HandleMessage(
                "{\"jsonrpc\":\"2.0\",\"id\":12,\"method\":\"tools/call\",\"params\":{\"name\":\"tia_ob1_wire_fb\",\"arguments\":{\"fbNames\":[\"MotorCtrl_FB\"]}}}"
            );
            using (var wireDoc = JsonDocument.Parse(wireResp!))
            {
                var sc = wireDoc.RootElement.GetProperty("result").GetProperty("structuredContent");
                Assert.True(sc.GetProperty("ok").GetBoolean());
                Assert.False(sc.GetProperty("rolledBack").GetBoolean());
            }
        }

        [Fact]
        public void ToolSchemas_IncludeDescriptionsEnumsAndArrayItems()
        {
            var tmpDir = Path.Combine(Path.GetTempPath(), $"tiamcp_schema_{Guid.NewGuid():N}");
            var options = CliOptions.Parse(
                new[] { "--fake-session", "--allow-write", "--snapshot-dir", tmpDir },
                _ => null
            );
            var session = new TiaMcp.Server.Openness.InMemoryTiaSession(options.DeviceName);
            var registry = new McpToolRegistry(options, session, new SnapshotManager(tmpDir));
            var server = new McpProtocolServer(registry);

            var listJson = server.HandleMessage("{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/list\"}");
            Assert.NotNull(listJson);
            using var doc = JsonDocument.Parse(listJson!);
            var tools = doc.RootElement.GetProperty("result").GetProperty("tools")
                .EnumerateArray()
                .ToDictionary(el => el.GetProperty("name").GetString()!, el => el, StringComparer.Ordinal);

            Assert.Equal(10, tools.Count);

            // 每个工具的每个属性都必须有非空 description
            foreach (var kv in tools)
            {
                var props = kv.Value.GetProperty("inputSchema").GetProperty("properties");
                foreach (var prop in props.EnumerateObject())
                {
                    Assert.True(
                        prop.Value.TryGetProperty("description", out var descEl) &&
                        !string.IsNullOrWhiteSpace(descEl.GetString()),
                        $"工具 {kv.Key} 参数 {prop.Name} 缺少 description"
                    );
                }
            }

            // tia_plc_read.kind enum
            var readKinds = tools["tia_plc_read"].GetProperty("inputSchema").GetProperty("properties")
                .GetProperty("kind").GetProperty("enum").EnumerateArray().Select(e => e.GetString()).ToList();
            Assert.Equal(
                new[] { "blocks", "block_source", "tags", "udts", "watch_tables", "cross_references" },
                readKinds
            );

            // tia_block_write.format enum 与 edits items
            var bwProps = tools["tia_block_write"].GetProperty("inputSchema").GetProperty("properties");
            var bwFormats = bwProps.GetProperty("format").GetProperty("enum").EnumerateArray().Select(e => e.GetString()).ToList();
            Assert.Equal(new[] { "scl", "xml" }, bwFormats);

            var editItemProps = bwProps.GetProperty("edits").GetProperty("items").GetProperty("properties");
            Assert.True(editItemProps.TryGetProperty("startLine", out _));
            Assert.True(editItemProps.TryGetProperty("endLine", out _));
            Assert.True(editItemProps.TryGetProperty("replacement", out _));

            // tia_tag_write.action enum
            var tagActions = tools["tia_tag_write"].GetProperty("inputSchema").GetProperty("properties")
                .GetProperty("action").GetProperty("enum").EnumerateArray().Select(e => e.GetString()).ToList();
            Assert.Equal(new[] { "upsert", "create", "update", "delete" }, tagActions);

            // tia_project_save_or_archive.action enum
            var saveActions = tools["tia_project_save_or_archive"].GetProperty("inputSchema").GetProperty("properties")
                .GetProperty("action").GetProperty("enum").EnumerateArray().Select(e => e.GetString()).ToList();
            Assert.Equal(new[] { "save", "archive" }, saveActions);

            // tia_ob1_wire_fb.fbNames items
            var fbItems = tools["tia_ob1_wire_fb"].GetProperty("inputSchema").GetProperty("properties")
                .GetProperty("fbNames").GetProperty("items");
            Assert.Equal("string", fbItems.GetProperty("type").GetString());

            // 实测使用 replacement 字段调用 tia_block_write 行编辑并通过 tia_snapshot_list 查询
            var editResp = server.HandleMessage(
                "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/call\",\"params\":{\"name\":\"tia_block_write\",\"arguments\":{\"blockName\":\"MotorCtrl_FB\",\"format\":\"scl\",\"edits\":[{\"startLine\":2,\"endLine\":2,\"replacement\":\"TITLE = Edited via replacement field\"}]}}}"
            );
            using (var editDoc = JsonDocument.Parse(editResp!))
            {
                var sc = editDoc.RootElement.GetProperty("result").GetProperty("structuredContent");
                Assert.True(sc.GetProperty("ok").GetBoolean());
            }
            Assert.Contains("TITLE = Edited via replacement field", session.Blocks["MotorCtrl_FB"].Source);

            var snapResp = server.HandleMessage(
                "{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"tia_snapshot_list\",\"arguments\":{\"limit\":10,\"includeUndone\":false}}}"
            );
            using (var snapDoc = JsonDocument.Parse(snapResp!))
            {
                var sc = snapDoc.RootElement.GetProperty("result").GetProperty("structuredContent");
                Assert.True(sc.GetProperty("ok").GetBoolean());
                Assert.Equal(1, sc.GetProperty("returnedCount").GetInt32());
                Assert.Equal("MotorCtrl_FB", sc.GetProperty("snapshots")[0].GetProperty("targetName").GetString());
            }
        }
    }
}
