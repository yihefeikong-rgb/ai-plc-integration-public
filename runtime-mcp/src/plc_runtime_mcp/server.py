"""AI-PLC v2 统一运行态与安全 MCP Server（uv + MCPServer + SafetyGate）。

默认仅注册 7 个 L0/L1 只读与静态检查工具。
仅当显式设置 PLC_ALLOW_WRITE=true（或 RUNTIME_ALLOW_WRITE=true）时，
才额外注册 2 个 L3 隔离仿真写工具（plc_write_tags_safe、plc_plcsim_control）。
L4 真实产线写入默认硬禁用。
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from plc_runtime_mcp.config import (
    RuntimeSettings,
    TargetConfigurationError,
    validate_control_target,
)
from plc_runtime_mcp.doctor import run_doctor
from plc_runtime_mcp.drivers import (
    FactoryIoDriver,
    MelsecDriver,
    ModbusDriver,
    OpcUaDriver,
    PlcsimDriver,
    ProtocolDriver,
    S7Driver,
    is_opcua_node_id,
    node_id_to_tag_name,
    parse_s7_write_value,
)
from plc_runtime_mcp.linters import lint_scl, validate_ladder_spec
from plc_runtime_mcp.safety import (
    InterlockConfigError,
    RiskLevel,
    SafetyGate,
    is_forbidden_tag_name,
)

_RAW_S7_ADDR_RE = re.compile(r"^(?:DB\d+\.)?M(?:[BWD]\d+|\d+\.\d+|\d+)$", re.IGNORECASE)


@dataclass
class RuntimeContext:
    """运行态 MCP 服务器上下文（便于测试隔离注入）。"""

    settings: RuntimeSettings
    safety_gate: SafetyGate
    s7: S7Driver
    opcua: OpcUaDriver
    modbus: ModbusDriver
    melsec: MelsecDriver
    plcsim: PlcsimDriver
    factory_io: FactoryIoDriver

    def driver_for(self, protocol: str) -> ProtocolDriver:
        key = protocol.strip().lower()
        mapping: dict[str, ProtocolDriver] = {
            "s7": self.s7,
            "opcua": self.opcua,
            "modbus": self.modbus,
            "melsec": self.melsec,
        }
        driver = mapping.get(key)
        if driver is None:
            raise ValueError(
                f"不支持的协议: {protocol!r}（支持 s7 / opcua / modbus / melsec）"
            )
        return driver


def build_runtime_context(
    *,
    settings: RuntimeSettings | None = None,
    safety_gate: SafetyGate | None = None,
) -> RuntimeContext:
    cfg = settings or RuntimeSettings()
    s7 = S7Driver(settings=cfg)
    opcua = OpcUaDriver(settings=cfg)
    modbus = ModbusDriver(settings=cfg)
    melsec = MelsecDriver(settings=cfg)
    plcsim = PlcsimDriver(settings=cfg, s7_simulator=s7.simulator)
    factory_io = FactoryIoDriver(settings=cfg)

    def _default_bit_reader(bit_name: str) -> bool | None:
        if is_opcua_node_id(bit_name):
            return opcua.read_safety_bit_sync(bit_name)
        val = s7.read_safety_bit_sync(bit_name)
        if val is not None:
            return val
        return opcua.read_safety_bit_sync(bit_name)

    async def _default_async_bit_reader(bit_name: str) -> bool | None:
        if is_opcua_node_id(bit_name):
            return await opcua.read_safety_bit_async(bit_name)
        val = s7.read_safety_bit_sync(bit_name)
        if val is not None:
            return val
        return await opcua.read_safety_bit_async(bit_name)

    gate = safety_gate or SafetyGate(
        settings=cfg,
        bit_reader=_default_bit_reader,
        async_bit_reader=_default_async_bit_reader,
    )
    if safety_gate is None:
        gate.set_bit_reader(_default_bit_reader)
        gate.set_async_bit_reader(_default_async_bit_reader)

    return RuntimeContext(
        settings=cfg,
        safety_gate=gate,
        s7=s7,
        opcua=opcua,
        modbus=modbus,
        melsec=melsec,
        plcsim=plcsim,
        factory_io=factory_io,
    )


def create_server(
    *,
    settings: RuntimeSettings | None = None,
    context: RuntimeContext | None = None,
) -> tuple[MCPServer, RuntimeContext]:
    """构建配置好工具集与安全注解的 MCPServer 实例。"""
    ctx = context or build_runtime_context(settings=settings)
    cfg = ctx.settings
    server = MCPServer("plc-runtime-mcp")

    # ── L1 离线静态检查（默认注册） ────────────────────────────────────

    @server.tool(
        name="plc_lint_scl",
        description=(
            "离线静态检查西门子 SCL 源代码语法、IEC 实例 # 前缀、"
            "EN/ENO、MB_CLIENT 与语句块成对闭合。"
        ),
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def plc_lint_scl(scl_code: str) -> dict[str, Any]:
        issues = lint_scl(scl_code)
        return {
            "ok": len(issues) == 0,
            "issue_count": len(issues),
            "issues": issues,
        }

    @server.tool(
        name="plc_validate_ladder",
        description=(
            "离线校验 LadderSpec JSON Schema 与梯形图语义安全（急停/过载/正反转互锁、防双线圈）。"
        ),
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def plc_validate_ladder(ladder_spec_json: str) -> dict[str, Any]:
        try:
            parsed = json.loads(ladder_spec_json)
        except json.JSONDecodeError as exc:
            return {
                "valid": False,
                "schema_valid": False,
                "safety_valid": False,
                "schema_errors": [f"JSON 解析失败: {exc}"],
                "safety_warnings": [],
            }
        if not isinstance(parsed, dict):
            return {
                "valid": False,
                "schema_valid": False,
                "safety_valid": False,
                "schema_errors": ["LadderSpec 根节点必须是 JSON 对象"],
                "safety_warnings": [],
            }
        typed_spec = {str(k): v for k, v in cast(dict[str, Any], parsed).items()}
        return validate_ladder_spec(
            typed_spec, schema_path=cfg.resolved_ladder_schema_path()
        )

    # ── L0 运行态只读探测与读取（默认注册） ─────────────────────────────

    @server.tool(
        name="plc_probe",
        description="探测 S7 / OPC UA / Modbus / MELSEC 协议连通性与受控目标身份。",
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=True,
        ),
    )
    async def plc_probe(protocol: str = "s7") -> dict[str, Any]:
        try:
            driver = ctx.driver_for(protocol)
            res = await driver.probe()
            return res.to_dict()
        except (ValueError, TargetConfigurationError) as exc:
            return {"protocol": protocol, "reachable": False, "error": str(exc)}

    @server.tool(
        name="plc_read_tags",
        description="统一多协议只读读取变量/寄存器/DB 值，返回数据类型与时间戳。",
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=True,
        ),
    )
    async def plc_read_tags(protocol: str, addresses: list[str]) -> dict[str, Any]:
        try:
            driver = ctx.driver_for(protocol)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "results": []}

        results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        for addr in addresses:
            try:
                item = await driver.read_tag(addr)
                results.append(item.to_dict())
            except Exception as exc:
                errors.append({"address": addr, "error": str(exc)})
        return {
            "ok": len(errors) == 0,
            "protocol": protocol,
            "results": results,
            "errors": errors,
        }

    @server.tool(
        name="plc_browse_nodes",
        description="浏览 OPC UA 地址空间（带 max_depth / max_nodes 预算与截断计数）。",
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=True,
        ),
    )
    async def plc_browse_nodes(
        root_node_id: str = "i=85",
        max_depth: int = 4,
        max_nodes: int = 500,
    ) -> dict[str, Any]:
        try:
            return await ctx.opcua.browse_nodes(
                root_node_id=root_node_id,
                max_depth=max_depth,
                max_nodes=max_nodes,
            )
        except (KeyError, TargetConfigurationError) as exc:
            return {"ok": False, "error": str(exc), "nodes": [], "truncated_count": 0}

    @server.tool(
        name="plc_plcsim_status",
        description="只读查询 PLCSIM Advanced 受控实例状态与 Factory I/O 联机状态。",
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def plc_plcsim_status(instance_name: str = "") -> dict[str, Any]:
        try:
            sim_status = ctx.plcsim.status(instance_name=instance_name).to_dict()
            fio_status = ctx.factory_io.status()
            return {"ok": True, "plcsim": sim_status, "factory_io": fio_status}
        except TargetConfigurationError as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="plc_safety_status",
        description=(
            "查看安全门禁状态：互锁规则加载状态、熔断器计数/状态、急停锁存与 HMAC 审计链完整性。"
        ),
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def plc_safety_status() -> dict[str, Any]:
        status = ctx.safety_gate.safety_status()
        status["write_gate_enabled"] = cfg.write_enabled
        status["real_device_hard_disabled"] = True
        return status

    # ── L3 隔离仿真写入与控制（仅 PLC_ALLOW_WRITE=true 时注册） ─────────

    if cfg.write_enabled:

        @server.tool(
            name="plc_write_tags_safe",
            description=(
                "受控安全写入入口（L3 隔离仿真）：目标防漂移 → 禁写拦截 → 熔断/互锁/限幅/冷却 → "
                "影子预检 → 双人确认 → 先审计后执行（HMAC 链）→ 写入 → 事后只读回验。"
            ),
            annotations=ToolAnnotations(
                read_only_hint=False,
                destructive_hint=True,
                idempotent_hint=False,
                open_world_hint=True,
            ),
        )
        async def plc_write_tags_safe(
            protocol: str,
            address: str,
            value: Any,
            operator: str = "ai-agent",
            confirmation_token: str = "",
            target_ip: str = "",
            opcua_endpoint: str = "",
            real_device: bool = False,
        ) -> dict[str, Any]:
            risk = RiskLevel.L4_REAL_DEVICE if real_device else RiskLevel.L3_SIM_CONTROL
            proto = protocol.strip().lower()
            try:
                driver = ctx.driver_for(proto)
            except ValueError as exc:
                return {"ok": False, "allowed": False, "reason": str(exc)}

            # 解析语义标签名 + S7 物理地址白名单强约束
            semantic_tag = address
            write_value = value
            device_id = ""
            resolved_ip: str | None = target_ip or None
            resolved_ep: str | None = opcua_endpoint or None

            if proto == "s7":
                try:
                    target = validate_control_target(cfg)
                except TargetConfigurationError as exc:
                    return {"ok": False, "allowed": False, "reason": f"目标漂移被拒绝: {exc}"}
                device_id = ctx.s7.device_id
                resolved_ip = target_ip or target.plc_ip
                if _RAW_S7_ADDR_RE.fullmatch(address.strip()):
                    try:
                        mapping = ctx.safety_gate.validator.resolve_s7_write_address(address)
                    except InterlockConfigError as exc:
                        return {"ok": False, "allowed": False, "reason": str(exc)}
                    if mapping is None:
                        return {
                            "ok": False,
                            "allowed": False,
                            "reason": f"未映射的 S7 原始地址禁止写入（fail-closed）: {address}",
                        }
                    semantic_tag = mapping.target
                    try:
                        write_value = parse_s7_write_value(address, value)
                    except ValueError as exc:
                        return {"ok": False, "allowed": False, "reason": f"S7 写入值无效: {exc}"}
            elif proto == "opcua":
                device_id = ctx.opcua.device_id
                resolved_ep = opcua_endpoint or ctx.opcua.endpoint
                semantic_tag = node_id_to_tag_name(address)
            elif proto == "modbus":
                device_id = ctx.modbus.device_id
            elif proto == "melsec":
                device_id = ctx.melsec.device_id

            if is_forbidden_tag_name(address) or is_forbidden_tag_name(semantic_tag):
                ctx.safety_gate.fuse.record_error(
                    f"禁止写入安全标签: {semantic_tag}", operator=operator
                )
                return {
                    "ok": False,
                    "allowed": False,
                    "reason": f"禁止写入安全标签: {semantic_tag}",
                }

            current_value: Any = None
            try:
                current_read = await driver.read_tag(address)
                current_value = current_read.value
            except Exception:
                current_value = None

            async def _do_write() -> Any:
                return await driver.write_tag(address, write_value)

            async def _do_readback() -> Any:
                return (await driver.read_tag(address)).value

            result = await ctx.safety_gate.execute_safe_write(
                protocol=proto,
                tag_name=semantic_tag,
                value=write_value,
                device_id=device_id,
                write_fn=_do_write,
                readback_fn=_do_readback,
                current_value=current_value,
                operator=operator,
                confirmation_token=confirmation_token,
                target_ip=resolved_ip,
                opcua_endpoint=resolved_ep,
                risk_level=risk,
            )
            payload = result.to_dict()
            payload["ok"] = result.allowed
            payload["protocol"] = proto
            payload["address"] = address
            payload["semantic_tag"] = semantic_tag
            return payload

        @server.tool(
            name="plc_plcsim_control",
            description=(
                "启动/停止/恢复黄金快照（仅限白名单 isolated_plcsim_v21 实例，"
                "未传 confirm=True 时只返回预览）。"
            ),
            annotations=ToolAnnotations(
                read_only_hint=False,
                destructive_hint=True,
                idempotent_hint=False,
                open_world_hint=False,
            ),
        )
        def plc_plcsim_control(
            action: str,
            instance_name: str = "",
            ip: str = "",
            confirm: bool = False,
            operator: str = "ai-agent",
        ) -> dict[str, Any]:
            try:
                if confirm:
                    ctx.safety_gate.audit.begin_control_operation(
                        operation=f"plcsim.{action}",
                        target=instance_name or cfg.plcsim_instance,
                        actor=operator,
                        params={"action": action, "ip": ip or cfg.plc_ip},
                    )
                return ctx.plcsim.control(
                    action=action,
                    instance_name=instance_name,
                    ip=ip,
                    confirm=confirm,
                )
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

    return server, ctx


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="plc-runtime-mcp",
        description="AI-PLC v2 统一运行态协议与 SafetyGate 安全护栏 MCP Server",
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="只读执行环境与安全配置诊断并输出 JSON 报告（不启动 stdio）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口（支持 --doctor 只读自检与默认 stdio MCP 传输）。"""
    parser = _build_cli_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.doctor:
        report = run_doctor()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report.get("ready") else 1

    server, _ = create_server()
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
