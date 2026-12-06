using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

namespace TiaMcp.Server.Mcp
{
    /// <summary>
    /// 轻量级原生 C# MCP JSON-RPC 2.0 Stdio 服务器（零外部重型宿主依赖，完整支持 initialize / ping / tools/list / tools/call）。
    /// </summary>
    public sealed class McpProtocolServer
    {
        private const string ProtocolVersion = "2024-11-05";
        private readonly McpToolRegistry _registry;

        private static readonly JsonSerializerOptions JsonOpts = new JsonSerializerOptions
        {
            PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
            WriteIndented = false,
        };

        public McpProtocolServer(McpToolRegistry registry)
        {
            _registry = registry ?? throw new ArgumentNullException(nameof(registry));
        }

        public void RunStdio(TextReader input, TextWriter output)
        {
            string? line;
            while ((line = input.ReadLine()) != null)
            {
                var trimmed = line.Trim();
                if (string.IsNullOrEmpty(trimmed))
                    continue;
                var response = HandleMessage(trimmed);
                if (response != null)
                {
                    output.WriteLine(response);
                    output.Flush();
                }
            }
        }

        public string? HandleMessage(string rawJson)
        {
            JsonDocument doc;
            try
            {
                doc = JsonDocument.Parse(rawJson);
            }
            catch (JsonException ex)
            {
                return BuildError(null, -32700, $"Parse error: {ex.Message}");
            }

            using (doc)
            {
                var root = doc.RootElement;
                object? id = root.TryGetProperty("id", out var idProp) ? ExtractId(idProp) : null;
                if (!root.TryGetProperty("method", out var methodProp) || methodProp.ValueKind != JsonValueKind.String)
                {
                    return id == null ? null : BuildError(id, -32600, "Invalid Request: missing method");
                }

                var method = methodProp.GetString()!;
                JsonElement? @params = root.TryGetProperty("params", out var p) ? p : (JsonElement?)null;

                // Notification（无 id）无需响应
                if (method.StartsWith("notifications/", StringComparison.Ordinal) && id == null)
                    return null;

                try
                {
                    switch (method)
                    {
                        case "initialize":
                            return BuildResult(id, new
                            {
                                protocolVersion = ProtocolVersion,
                                capabilities = new { tools = new { listChanged = false } },
                                serverInfo = new { name = "tia-mcp", version = "2.0.0" },
                            });

                        case "ping":
                            return BuildResult(id, new { });

                        case "tools/list":
                            return BuildResult(id, new { tools = _registry.ListTools() });

                        case "tools/call":
                            return HandleToolCall(id, @params);

                        default:
                            return BuildError(id, -32601, $"Method not found: {method}");
                    }
                }
                catch (Exception ex)
                {
                    return BuildError(id, -32603, ex.Message);
                }
            }
        }

        private string HandleToolCall(object? id, JsonElement? @params)
        {
            if (@params == null || @params.Value.ValueKind != JsonValueKind.Object ||
                !@params.Value.TryGetProperty("name", out var nameProp) || nameProp.ValueKind != JsonValueKind.String)
            {
                return BuildError(id, -32602, "Invalid params: missing tool name");
            }

            var toolName = nameProp.GetString()!;
            JsonElement? args = @params.Value.TryGetProperty("arguments", out var argProp)
                ? argProp
                : (JsonElement?)null;

            try
            {
                var payload = _registry.Invoke(toolName, args);
                var serialized = JsonSerializer.Serialize(payload, JsonOpts);
                return BuildResult(id, new
                {
                    content = new[] { new { type = "text", text = serialized } },
                    structuredContent = payload,
                    isError = false,
                });
            }
            catch (Exception ex)
            {
                var errObj = new { ok = false, error = ex.Message };
                return BuildResult(id, new
                {
                    content = new[] { new { type = "text", text = JsonSerializer.Serialize(errObj, JsonOpts) } },
                    structuredContent = errObj,
                    isError = true,
                });
            }
        }

        private static object? ExtractId(JsonElement el)
        {
            switch (el.ValueKind)
            {
                case JsonValueKind.Number:
                    return el.TryGetInt64(out var i) ? (object)i : el.GetDouble();
                case JsonValueKind.String:
                    return el.GetString();
                default:
                    return null;
            }
        }

        private static string BuildResult(object? id, object result)
        {
            var envelope = new Dictionary<string, object?>
            {
                ["jsonrpc"] = "2.0",
                ["id"] = id,
                ["result"] = result,
            };
            return JsonSerializer.Serialize(envelope, JsonOpts);
        }

        private static string BuildError(object? id, int code, string message)
        {
            var envelope = new Dictionary<string, object?>
            {
                ["jsonrpc"] = "2.0",
                ["id"] = id,
                ["error"] = new { code, message },
            };
            return JsonSerializer.Serialize(envelope, JsonOpts);
        }
    }
}
