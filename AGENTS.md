# AGENTS.md — AI-PLC v2 唯一行为规范与安全红线

本文件是面向 Claude Code / Codex / Gemini CLI / Cursor 等 AI Coding Agent 的唯一规范入口。

## 1. 架构概览（Agent-First + 双 MCP + Skills）

本仓库采用极简双 MCP 物理边界拆分架构（零前端工作台、零 FastAPI 后端、零 ChromaDB）：

- **`tia-mcp/`（纯 C#，`net48` x64 / `net8.0`）**：原生 Siemens TIA Portal V21 Openness MCP Server + `TiaMcp.CartGen`。负责工程只读检查、块/标签/UDT/交叉引用读取、快照列表查询、LAD SimaticML XML 生成、受控块导入（写前快照 + 编译校验 + 新增错误自动回滚 + F-Block 禁写 + OB1 挂载 FB），支持 `--fake-session` 内存仿真与 `--allow-headless` 可选冷启动。**严禁接触 PLC 运行态 Run/Stop 或 IO 实时写入。**
- **`runtime-mcp/`（强类型 Python 3.12+，`uv` + `FastMCP` + `Pydantic` + `Pyright strict`）**：统一运行态协议通信（S7 / OPC UA / Modbus TCP / 三菱 MC / PLCSIM Advanced / Factory I/O）、确定性 `SafetyGate` 安全护栏、`scl_lint` / `lad_ast` / `ladder_validator` 静态检查器与本地离线协议仿真器。
- **`contracts/`**：跨语言唯一契约真相源（`ladder_spec.schema.json`、`tool_annotations.json`、`risk_levels.yaml`）。
- **`config/`**：纯环境变量驱动的受控目标与互锁规则（`target.example.yaml`、`interlock-rules.yml`），**仓库内严禁硬编码本机绝对路径**。
- **`skills/`**：标准 Agent Skills（`siemens-scl`、`siemens-ladder`、`plc-commissioning`），按需查阅，替代历史向量数据库。

## 2. 六条不可破坏的安全不变量（Safety Invariants）

任何代码修改、工具调用或重构均不得破坏以下 6 条红线（违反即阻断）：

1. **Fail-Closed 默认失败关闭**：配置缺失、YAML 解析失败、环境变量非法（如 `SAFETY_MAX_CONSECUTIVE_ERRORS` 非正整数回退为 `1`）、熔断状态文件损坏、安全位无法读取时，一律拒绝写入，严禁静默放行。
2. **目标身份强绑定**：所有 TIA / PLCSIM / S7 / OPC UA 写入必须严格校验 `target.profile=isolated_plcsim_v21`、`tia_version=V21`、工程路径、PLCSIM 实例名与 PLC IP，拒绝任何目标漂移。
3. **安全位与 F-Block 绝对禁写**：任何匹配 `FORBIDDEN_PATTERNS`（`ESTOP`、`EMERGENCY`、`E_STOP`、`SAFETY`、`SAFE_`、`S_ESTOP`）的变量，以及 TIA 工程中的 Fail-Safe（F-Block）块，永远只读不可写。
4. **互锁前置与物理限幅**：写入前必须实时读取 `config/interlock-rules.yml` 中声明的 `require_bits`（如 `DB1.SafetyOK`、`DB1.EmergencyStopOff`），并强制执行 `min_value` / `max_value`、`cooldown_seconds`、跳变检测与急停恢复重新确认契约。
5. **连续异常自动熔断**：连续失败达到阈值（默认 `3` 次，非法配置 fail-closed 回退为 `1` 次）立即触发全局写熔断并原子持久化状态，需人工显式消费一次性确认令牌后方可复位。
6. **先审计后执行（HMAC-SHA256 哈希链）**：所有写意图与熔断事件必须先写入带跨进程文件锁与敏感信息脱敏的 HMAC 链式审计日志再下发 PLC；审计链损坏或存储不可写时阻断写入（fail-closed）。

## 3. 默认只读与写闸门

- `tia-mcp` 默认仅注册 **5 个只读/离线工具**（`tia_project_inspect`、`tia_plc_read`、`tia_compile_check`、`tia_ladder_generate_xml`、`tia_snapshot_list`）。显式传入 `--allow-write` 后才注册 **5 个 L2 工程写入工具**（`tia_block_write`、`tia_tag_write`、`tia_ob1_wire_fb`、`tia_project_save_or_archive`、`tia_undo`，全部标记 `destructiveHint=true`）。
  - 启动参数补充：`--fake-session` 启用内存仿真 TIA V21 工程会话（供无 TIA 环境与离线 CI）；默认仅 attach 已打开的 TIA V21 进程，仅显式传入 `--allow-headless` 时才允许无界面冷启动。
- `runtime-mcp` 默认仅注册 **7 个只读/离线工具**（`plc_lint_scl`、`plc_validate_ladder`、`plc_probe`、`plc_read_tags`、`plc_browse_nodes`、`plc_plcsim_status`、`plc_safety_status`）。显式设置 `PLC_ALLOW_WRITE=true` 后才注册 **2 个 L3 隔离仿真写入工具**（`plc_write_tags_safe`、`plc_plcsim_control`）。
- **L4 真实产线设备默认硬禁用**。
- 启动 TIA Portal、PLCSIM Advanced、Factory I/O 或任何真实写操作前，必须先获得用户明确授权；验收报告严格区分静态离线通过与真机/仿真动态结果。

## 4. 推荐 Agent 工程工作流

1. **编写 SCL**：读取 `skills/siemens-scl/SKILL.md` 及对应模板 → 生成 SCL 代码 → 调用 `plc_lint_scl` 静态校验至 0 违规 →（如已开启 `--allow-write`）调用 `tia_block_write`（自动快照 + 编译检查 + 新增错误自动回滚）→ 调用 `tia_ob1_wire_fb` 挂载到 OB1（必要时可用 `tia_snapshot_list` 与 `tia_undo` 查看和恢复快照）。
2. **编写 LAD**：读取 `skills/siemens-ladder/SKILL.md` 及 JSON 模板 → 生成 LadderSpec JSON → 调用 `plc_validate_ladder` 校验 Schema + 语义安全（急停/过载/正反转互锁/防双线圈） → 调用 `tia_ladder_generate_xml` 生成 SimaticML XML → 受控导入。
3. **运行态调试**：先调用 `plc_probe` / `plc_read_tags` / `plc_safety_status` 做只读排查 → 参考 `skills/plc-commissioning/SKILL.md` → 如需仿真写入，必须走 `plc_write_tags_safe`。

## 5. 开发与离线验收命令

```bash
# Python runtime-mcp（uv 管理）
cd runtime-mcp
uv sync --extra dev
uv run ruff check .
uv run pyright
uv run pytest --ignore=tests/test_e2e_dual_mcp_stdio.py
# 只读环境与安全状态自检（不启动 stdio）
uv run plc-runtime-mcp --doctor

# C# tia-mcp（.NET SDK）
cd tia-mcp
dotnet build TiaMcp.sln
dotnet test TiaMcp.sln
# 环境自检（只读，不启动 TIA GUI）
./src/TiaMcp.Server/bin/Debug/net48/TiaMcp.Server.exe --doctor
# 无 TIA 环境离线仿真（Stdio MCP）
dotnet run --project src/TiaMcp.Server/TiaMcp.Server.csproj --framework net8.0 -- --fake-session

# 全仓 Makefile 捷径（需安装 make）
make test
make test-e2e
make doctor-py
```

## 6. 仓库协作纪律

- 令牌、密码、HMAC 密钥绝不写入日志、代码或提交。
- 未经用户明确要求，不执行 `git add` / `commit` / `push` / `reset` / 强推 / 删分支。
- 涉及安全边界、工具注解或公开接口的变更，必须同步更新 `contracts/tool_annotations.json`、`README.md` 与 `README_EN.md`。
