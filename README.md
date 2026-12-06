# AI-PLC v2（Agent-First + 双 MCP + Skills）

[English](README_EN.md) · 中文

> **项目定位：面向通用 AI Coding Agent（Claude Code / Codex / Gemini CLI / Cursor）的西门子 TIA Portal V21 工程态 MCP + 多协议 PLC 运行态安全护栏平台。**
> 它**不是**安全 PLC、急停回路替代品，也未经真实产线认证。真实产线设备写入（L4）默认硬禁用。

## 架构概览

v2 彻底废弃了历史 Electron/React 桌面工作台、FastAPI 后端、ChromaDB 向量库与多头重复 MCP 入口，重构为物理边界清晰的**双 MCP + Agent Skills** 极简架构：

```text
Layer 1: 通用 AI Agent 外壳（Claude Code / Codex / Gemini CLI / Cursor）
   ├── 通过 AGENTS.md + skills/ 注入西门子 SCL/LAD 规范与 25 篇工程手册
   └── 通过 .mcp.json 挂载两个职责彻底解耦的本地 MCP Server
          │
          ├──► tia-mcp/      (纯 C# net48 x64 / net8.0 原生 TIA Portal V21 Openness MCP + CartGen)
          │                  默认只读（5 工具）；--allow-write 才注册受保护 L2 写工具（5 工具）
          │                  写前快照 + UndoJournal + 乐观锁 + 编译新增错误自动回滚 + F-Block 禁写 + --fake-session
          │                  绝对不接触 PLC 运行态 Run/Stop 或实时 IO
          │
          └──► runtime-mcp/  (强类型 Python 3.12+, uv + MCPServer + Pydantic + Pyright strict)
                             默认只读（7 工具）；PLC_ALLOW_WRITE=true 才注册 L3 仿真写工具（2 工具）
                             统一 S7 / OPC UA / Modbus / MELSEC / PLCSIM / Factory I/O 驱动与离线仿真器
                             内建 6 条确定性安全不变量（SafetyGate）+ scl_lint / ladder_validator
```

## 仓库目录树

```text
├── AGENTS.md                  # 唯一 Agent 行为规范与安全红线入口
├── CLAUDE.md                  # Claude Code 精简入口（指向 AGENTS.md）
├── .mcp.json.example          # 标准 MCP 客户端配置模板（含只读与可选读写预设）
├── .env.example               # 纯环境变量配置模板（零本机路径硬编码）
├── config/
│   ├── target.example.yaml    # 唯一受控目标配置模板
│   └── interlock-rules.yml    # 互锁规则、数值限幅、冷却时间与 S7 写入白名单
├── contracts/
│   ├── ladder_spec.schema.json # LadderSpec JSON Schema 契约
│   ├── tool_annotations.json  # 跨语言 MCP 工具注解唯一真相源（19 个工具）
│   └── risk_levels.yaml       # L0–L4 风险分级契约
├── tia-mcp/                   # C# 原生 TIA Portal V21 MCP Server
│   ├── TiaMcp.sln
│   ├── src/
│   │   ├── TiaMcp.Contracts/  # DTO、FailSafeGuard、OptimisticLock、SnapshotManager、OB1 生成器
│   │   ├── TiaMcp.CartGen/    # 原生 SimaticML V21 LAD XML 生成器（无第三方嵌套仓库依赖）
│   │   └── TiaMcp.Server/     # MCP JSON-RPC 2.0 入口、--doctor、--allow-write、--fake-session、--allow-headless、Openness V21
│   └── tests/TiaMcp.Tests/    # xUnit 离线单元测试（零 TIA 依赖）
├── runtime-mcp/               # Python 统一运行时与安全 MCP（uv 管理）
│   ├── pyproject.toml         # ruff + pyright strict + pytest
│   ├── src/plc_runtime_mcp/   # server / doctor / config / safety / drivers / linters / simulators
│   └── tests/                 # 安全不变量、工具注解锁、Linter 与多协议仿真回归测试
└── skills/                    # 标准 Agent Skills（彻底替代 ChromaDB RAG）
    ├── siemens-scl/           # SKILL.md + _rules.md + 20 个 SCL 行业模板
    ├── siemens-ladder/        # SKILL.md + ASCII_SPEC_V2 + 21 个 LAD JSON 模板
    └── plc-commissioning/     # SKILL.md + 25 篇 PLC 手册 + 25 个工程场景工作流
```

## MCP 工具矩阵（从 116 个收敛至 19 个）

### A. `tia-mcp`（C#，默认仅注册 L0/L1，传入 `--allow-write` 才注册 L2）

| 工具名 | 风险等级 | 默认注册 | MCP Annotations | 核心职责 |
| --- | :---: | :---: | --- | --- |
| `tia_project_inspect` | L0 | 是 | `readOnlyHint=true` | 只读查询 TIA V21 项目、设备树、机架插槽与只读状态 |
| `tia_plc_read` | L0 | 是 | `readOnlyHint=true` | 读取块列表、块源码/XML、UDT、标签表、监控表与交叉引用 |
| `tia_compile_check` | L0 | 是 | `readOnlyHint=true` | 只读编译检查，返回结构化错误列表 |
| `tia_ladder_generate_xml` | L1 | 是 | `readOnlyHint=true` | 调用内置 CartGen 将 LadderSpec JSON 转为 SimaticML XML |
| `tia_snapshot_list` | L0 | 是 | `readOnlyHint=true` | 只读查询持久化 UndoJournal 快照列表（按时间倒序返回元数据，不含完整源码） |
| `tia_block_write` | L2 | 否 | `destructiveHint=true` | F-Block 禁写 → 乐观锁 → 写前快照 → 编译验证 → 新增错误自动回滚 |
| `tia_tag_write` | L2 | 否 | `destructiveHint=true` | 安全标签拦截 + 地址冲突检查 + 写前快照 |
| `tia_ob1_wire_fb` | L2 | 否 | `destructiveHint=true` | 自动生成 MasterIO + MasterIO_DB + OB1 Main 并受控导入 |
| `tia_project_save_or_archive` | L2 | 否 | `destructiveHint=true` | 保存工程或生成时间戳 `.zap21` 归档 |
| `tia_undo` | L2 | 否 | `destructiveHint=true` | 读取持久化 `undo-journal.jsonl` 跨重启恢复写前快照 |

### B. `runtime-mcp`（Python `uv`，默认仅注册 L0/L1，`PLC_ALLOW_WRITE=true` 才注册 L3）

| 工具名 | 风险等级 | 默认注册 | MCP Annotations | 核心职责 |
| --- | :---: | :---: | --- | --- |
| `plc_lint_scl` | L1 | 是 | `readOnlyHint=true` | 离线检查 SCL 语法、IEC `#` 前缀、EN/ENO、`MB_CLIENT` 与块闭合 |
| `plc_validate_ladder` | L1 | 是 | `readOnlyHint=true` | 校验 LadderSpec Schema + 急停/过载/正反转互锁 + 双线圈检测 |
| `plc_probe` | L0 | 是 | `readOnlyHint=true` | 探测 S7 / OPC UA / Modbus / MELSEC 连通性与受控目标身份 |
| `plc_read_tags` | L0 | 是 | `readOnlyHint=true` | 统一多协议只读变量/寄存器/DB 值（带类型与时间戳） |
| `plc_browse_nodes` | L0 | 是 | `readOnlyHint=true` | 浏览 OPC UA 地址空间（带深度/节点数预算与截断计数） |
| `plc_plcsim_status` | L0 | 是 | `readOnlyHint=true` | 查询受控 PLCSIM Advanced 实例与 Factory I/O 状态 |
| `plc_safety_status` | L0 | 是 | `readOnlyHint=true` | 查询互锁规则状态、熔断器计数、急停锁存与 HMAC 审计链完整性 |
| `plc_write_tags_safe` | L3 | 否 | `destructiveHint=true` | 全链路安全写入（防漂移 → 禁写 → 互锁/限幅/冷却 → 影子 → 双人确认 → HMAC 先审计后执行 → 回读核验） |
| `plc_plcsim_control` | L3 | 否 | `destructiveHint=true` | 仅限白名单 `isolated_plcsim_v21` 实例启停/恢复黄金快照（未确认仅返回预览） |

## 6 条不可破坏的安全不变量

1. **Fail-Closed 默认失败关闭**：配置缺失、YAML/状态文件损坏、`SAFETY_MAX_CONSECUTIVE_ERRORS` 非法（回退为 `1`）、安全位读取失败一律拒绝写入。
2. **目标身份强绑定**：所有 S7 / OPC UA / PLCSIM / TIA 操作强制核验隔离目标身份，拒绝 IP/端点/工程路径漂移。
3. **安全位与 F-Block 绝对禁写**：匹配 `ESTOP` / `EMERGENCY` / `E_STOP` / `SAFETY` / `SAFE_` / `S_ESTOP` 的标签及所有 TIA Fail-Safe 块永久只读。
4. **互锁前置、急停锁存与物理限幅**：写前实时检查 `require_bits`、`min_value`/`max_value`、`cooldown_seconds`、10 倍跳变；急停触发后必须人工重新确认恢复。
5. **连续异常自动熔断**：默认连续 3 次异常即触发持久化全局写熔断（原子替换落盘），需人工消费一次性确认令牌方可复位。
6. **先审计后执行（HMAC-SHA256 链）**：写意图与熔断事件强制带跨进程文件锁与密钥脱敏写入哈希链；存储不可写或链损坏时阻断下发。

## 快速开始与离线验收

### 1. Python `runtime-mcp`

```bash
cd runtime-mcp
uv sync
uv run ruff check .
uv run pyright
uv run pytest --ignore=tests/test_e2e_dual_mcp_stdio.py

# 只读环境与安全配置自检（零写副作用，不启动 stdio）
uv run plc-runtime-mcp --doctor

# 校验构建 wheel / sdist 分发包
uv build
```

### 2. C# `tia-mcp`

```bash
cd tia-mcp
# 离线构建与测试（无需安装 TIA Portal）
dotnet build TiaMcp.sln
dotnet test TiaMcp.sln

# 无 TIA 环境内存仿真启动（供离线开发与双 MCP E2E 验证）
dotnet run --project src/TiaMcp.Server/TiaMcp.Server.csproj --framework net8.0 -- --fake-session

# 如本机安装了 TIA Portal V21，可通过环境变量链接真实 Openness DLL 构建 net48 并自检
# 默认仅 attach 已打开的 TIA Portal V21 进程；仅显式传入 --allow-headless 时才允许无界面冷启动
TIA_INSTALL_DIR="<你的 TIA Portal V21 安装目录>" dotnet build src/TiaMcp.Server/TiaMcp.Server.csproj -f net48
TIA_INSTALL_DIR="<你的 TIA Portal V21 安装目录>" ./src/TiaMcp.Server/bin/Debug/net48/TiaMcp.Server.exe --doctor
```

### 3. 全仓跨语言 E2E 与 Makefile 捷径

```bash
make test       # ruff + pyright + Python 离线单测 + dotnet test
make test-e2e   # 全量 skills 模板回归 + 跨语言双 MCP Stdio E2E 闭环测试
make doctor-py  # 运行 plc-runtime-mcp --doctor 只读自检
```

### 3. 在 Claude Code / Codex / Cursor 中挂载

复制 `.mcp.json.example` 为 `.mcp.json`（或按需配置环境变量），即可在 Agent 中直接发现两个 MCP Server 的只读工具，并配合 `skills/` 完成 SCL/LAD 生成、静态校验与受控调试。

## 许可

见 [LICENSE](LICENSE)。
