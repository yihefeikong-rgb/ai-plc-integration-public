# CLAUDE.md

本仓库采用 **AI-PLC v2（Agent-First + 双 MCP + Skills）** 架构。完整行为规范、6 条安全不变量、工具边界与工作流以仓库根目录的 [`AGENTS.md`](AGENTS.md) 为**唯一真相源**。

## 快速命令

```bash
# Python runtime-mcp（uv + ruff + pyright strict + pytest）
cd runtime-mcp
uv sync
uv run ruff check .
uv run pyright
uv run pytest

# C# tia-mcp（离线构建与 xUnit 测试，零 TIA 依赖）
cd tia-mcp
dotnet build TiaMcp.sln
dotnet test TiaMcp.sln
```

## 不可妥协红线

- 禁止 AI 操作急停回路、安全位（`ESTOP`/`EMERGENCY`/`SAFETY`/`SAFE_`）或 TIA Fail-Safe（F-Block）块。
- `tia-mcp` 默认只读（仅 `--allow-write` 启用 L2）；`runtime-mcp` 默认只读（仅 `PLC_ALLOW_WRITE=true` 启用 L3）；L4 真实产线硬禁用。
- 严禁在仓库中硬编码本机 `D:\` 绝对路径，或将令牌/密钥写入日志与提交。
- 未经用户明确要求，不执行 `git add` / `commit` / `push` / `reset` / 强推 / 删分支。
- 修改安全边界、工具注解或公开接口时，须同步更新 `contracts/tool_annotations.json`、`README.md` 与 `README_EN.md`。
