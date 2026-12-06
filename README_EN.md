# AI-PLC v2 (Agent-First + Dual MCP + Skills)

[中文](README.md) · English

> **Positioning: an Agent-First Siemens TIA Portal V21 Engineering MCP + Multi-Protocol PLC Runtime Safety Gate platform built for general-purpose AI Coding Agents (Claude Code / Codex / Gemini CLI / Cursor).**
> It is **not** a safety PLC, an emergency-stop substitute, or a production-certified control system. Real production PLC writes (L4) are hard-disabled by default.

## Architecture Overview

v2 removes the legacy Electron/React desktop workbench, FastAPI backend, ChromaDB vector store, and duplicated MCP entrypoints, consolidating into a clean **Dual MCP + Agent Skills** architecture with strict physical boundaries:

```text
Layer 1: General-Purpose AI Coding Agent (Claude Code / Codex / Gemini CLI / Cursor)
   ├── Loads Siemens SCL/LAD rules & 25 engineering manuals on demand via AGENTS.md + skills/
   └── Connects to two physically isolated local MCP servers via .mcp.json
          │
          ├──► tia-mcp/      (Native C# net48 x64 / net8.0 TIA Portal V21 Openness MCP + CartGen)
          │                  Read-only by default (5 tools); opt-in --allow-write registers 5 guarded L2 write tools
          │                  Pre-write snapshots + UndoJournal + optimistic lock + auto-rollback on compile errors + F-Block guard + --fake-session
          │                  Strictly engineering-only — never touches PLC Run/Stop or live IO
          │
          └──► runtime-mcp/  (Strongly typed Python 3.12+, uv + MCPServer + Pydantic + Pyright strict)
                             Read-only by default (7 tools); opt-in PLC_ALLOW_WRITE=true registers 2 L3 simulation write tools
                             Unified S7 / OPC UA / Modbus / MELSEC / PLCSIM / Factory I/O drivers + offline simulators
                             Deterministic SafetyGate enforcing 6 safety invariants + scl_lint / ladder_validator
```

## Repository Layout

```text
├── AGENTS.md                  # Single source of truth for Agent rules & safety red lines
├── CLAUDE.md                  # Slim Claude Code entrypoint pointing to AGENTS.md
├── .mcp.json.example          # Standard MCP client config template (read-only default + opt-in write preset)
├── .env.example               # Pure environment-variable template (zero hardcoded machine paths)
├── config/
│   ├── target.example.yaml    # Controlled target configuration template
│   └── interlock-rules.yml    # Interlock rules, limits, cooldowns, and S7 write address allowlist
├── contracts/
│   ├── ladder_spec.schema.json # LadderSpec JSON Schema contract
│   ├── tool_annotations.json  # Cross-language single source of truth for all 19 MCP tool annotations
│   └── risk_levels.yaml       # L0–L4 risk classification contract
├── tia-mcp/                   # Native C# TIA Portal V21 MCP Server
│   ├── TiaMcp.sln
│   ├── src/
│   │   ├── TiaMcp.Contracts/  # DTOs, FailSafeGuard, OptimisticLock, SnapshotManager, OB1 SCL generator
│   │   ├── TiaMcp.CartGen/    # Native SimaticML V21 LAD XML generator (zero nested third-party repos)
│   │   └── TiaMcp.Server/     # JSON-RPC 2.0 MCP server, --doctor, --allow-write, --fake-session, --allow-headless, Openness V21 session
│   └── tests/TiaMcp.Tests/    # Offline xUnit tests (zero TIA dependency)
├── runtime-mcp/               # Unified Python runtime & safety MCP (managed by uv)
│   ├── pyproject.toml         # ruff + pyright strict + pytest
│   ├── src/plc_runtime_mcp/   # server / doctor / config / safety / drivers / linters / simulators
│   └── tests/                 # Safety invariants, tool annotation lock, linter & protocol simulator tests
└── skills/                    # Standard Agent Skills (replaces ChromaDB RAG)
    ├── siemens-scl/           # SKILL.md + _rules.md + 20 SCL industry templates
    ├── siemens-ladder/        # SKILL.md + ASCII_SPEC_V2 + 21 LAD JSON templates
    └── plc-commissioning/     # SKILL.md + 25 PLC manuals + 25 engineering workflow prompts
```

## Converged MCP Tool Surface (116 → 19 Tools)

### A. `tia-mcp` (C#, L0/L1 default; L2 requires `--allow-write`)

| Tool | Risk | Default | MCP Annotations | Purpose |
| --- | :---: | :---: | --- | --- |
| `tia_project_inspect` | L0 | Yes | `readOnlyHint=true` | Read-only project, device tree, rack/slot, and mode inspection |
| `tia_plc_read` | L0 | Yes | `readOnlyHint=true` | Read block list, block source/XML, UDTs, tag tables, watch tables, cross-references |
| `tia_compile_check` | L0 | Yes | `readOnlyHint=true` | Read-only compile & consistency check with structured errors |
| `tia_ladder_generate_xml` | L1 | Yes | `readOnlyHint=true` | Generate SimaticML V21 LAD XML & `.io-map.json` via built-in CartGen |
| `tia_snapshot_list` | L0 | Yes | `readOnlyHint=true` | Read-only query of persistent UndoJournal snapshot metadata (reverse-chronological, without full source) |
| `tia_block_write` | L2 | No | `destructiveHint=true` | F-Block guard → optimistic lock → snapshot → compile check → auto-rollback on new errors |
| `tia_tag_write` | L2 | No | `destructiveHint=true` | Safety tag guard + address conflict check + pre-write snapshot |
| `tia_ob1_wire_fb` | L2 | No | `destructiveHint=true` | Generate MasterIO + MasterIO_DB + OB1 Main SCL and wire FBs safely |
| `tia_project_save_or_archive` | L2 | No | `destructiveHint=true` | Save project or create timestamped `.zap21` archive |
| `tia_undo` | L2 | No | `destructiveHint=true` | Restore pre-write snapshot from persistent `undo-journal.jsonl` across restarts |

### B. `runtime-mcp` (Python `uv`, L0/L1 default; L3 requires `PLC_ALLOW_WRITE=true`)

| Tool | Risk | Default | MCP Annotations | Purpose |
| --- | :---: | :---: | --- | --- |
| `plc_lint_scl` | L1 | Yes | `readOnlyHint=true` | Static check for SCL rules, IEC `#` prefix, EN/ENO, `MB_CLIENT`, paired blocks |
| `plc_validate_ladder` | L1 | Yes | `readOnlyHint=true` | LadderSpec JSON Schema + E-Stop/overload/fwd-rev interlock + double-coil detection |
| `plc_probe` | L0 | Yes | `readOnlyHint=true` | Probe S7 / OPC UA / Modbus / MELSEC reachability and target identity |
| `plc_read_tags` | L0 | Yes | `readOnlyHint=true` | Multi-protocol tag/register/DB reads with data type and timestamps |
| `plc_browse_nodes` | L0 | Yes | `readOnlyHint=true` | Budgeted OPC UA address-space browsing with truncation counts |
| `plc_plcsim_status` | L0 | Yes | `readOnlyHint=true` | Inspect whitelisted PLCSIM Advanced instance & Factory I/O status |
| `plc_safety_status` | L0 | Yes | `readOnlyHint=true` | Inspect interlock rule health, fuse state, E-Stop latch, and HMAC audit chain integrity |
| `plc_write_tags_safe` | L3 | No | `destructiveHint=true` | Guarded simulation write: target binding → forbidden guard → interlock/limits/cooldown → shadow → confirmation → audit-before-write → readback verification |
| `plc_plcsim_control` | L3 | No | `destructiveHint=true` | Start/stop/restore golden snapshot on whitelisted `isolated_plcsim_v21` only (preview unless `confirm=True`) |

## Six Non-Negotiable Safety Invariants

1. **Fail-Closed by Default**: Missing config, corrupt YAML/fuse state, invalid `SAFETY_MAX_CONSECUTIVE_ERRORS` (falls back to `1`), or unreadable safety bits always block writes.
2. **Strict Target Identity Binding**: All S7 / OPC UA / PLCSIM / TIA operations reject IP, endpoint, instance, or `.ap21` path drift.
3. **Absolute Read-Only Safety Bits & F-Blocks**: Any tag matching `ESTOP`/`EMERGENCY`/`E_STOP`/`SAFETY`/`SAFE_`/`S_ESTOP` and any Fail-Safe TIA block are permanently read-only.
4. **Interlocks, E-Stop Latch & Physical Limits**: Enforces live `require_bits`, `min_value`/`max_value`, `cooldown_seconds`, 10x jump limits, and explicit recovery re-confirmation after any E-Stop trip.
5. **Persistent Consecutive-Error Fuse**: Automatically trips and atomically persists global write lock after threshold failures (default 3); requires one-time human confirmation token to reset.
6. **Audit-Before-Execute (HMAC-SHA256 Chain)**: Every write intent and fuse event is redacted and appended to an inter-process-locked HMAC hash chain prior to PLC execution; audit failures block execution.

## Quick Start & Offline Verification

### 1. Python `runtime-mcp`

```bash
cd runtime-mcp
uv sync
uv run ruff check .
uv run pyright
uv run pytest --ignore=tests/test_e2e_dual_mcp_stdio.py

# Read-only environment & safety baseline diagnostics (zero side effects, no stdio)
uv run plc-runtime-mcp --doctor

# Build wheel & sdist distributions
uv build
```

### 2. C# `tia-mcp`

```bash
cd tia-mcp
# Offline build & tests (no TIA Portal required)
dotnet build TiaMcp.sln
dotnet test TiaMcp.sln

# In-memory fake session mode (for offline dev and dual-MCP E2E tests without TIA)
dotnet run --project src/TiaMcp.Server/TiaMcp.Server.csproj --framework net8.0 -- --fake-session

# Optional: link real TIA Portal V21 Openness DLLs via environment variable and run --doctor
# Attaches to an already-open TIA Portal V21 process by default; pass --allow-headless only to opt in to cold launch
TIA_INSTALL_DIR="<your TIA Portal V21 install dir>" dotnet build src/TiaMcp.Server/TiaMcp.Server.csproj -f net48
TIA_INSTALL_DIR="<your TIA Portal V21 安装目录>" ./src/TiaMcp.Server/bin/Debug/net48/TiaMcp.Server.exe --doctor
```

### 3. Dual-MCP E2E & Makefile Shortcuts

```bash
make test       # ruff + pyright + Python offline unit tests + dotnet test
make test-e2e   # Full skills template regression + cross-language dual-MCP Stdio E2E
make doctor-py  # Run plc-runtime-mcp --doctor read-only check
```

### 3. Client Setup

Copy `.mcp.json.example` to `.mcp.json` and open the repository in Claude Code, Codex, Gemini CLI, or Cursor to discover read-only tools and load `skills/` automatically.

## License

See [LICENSE](LICENSE).
