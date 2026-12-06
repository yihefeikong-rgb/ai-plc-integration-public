"""OPC UA 协议驱动（端点强绑定 + 地址空间预算浏览 + 离线仿真器支持）。"""

from __future__ import annotations

import importlib
import inspect
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, cast

from plc_runtime_mcp.config import (
    RuntimeSettings,
    approved_opcua_endpoint,
    require_opcua_endpoint,
    validate_control_target,
)
from plc_runtime_mcp.drivers.base import ProbeResult, ProtocolDriver, TagReadResult
from plc_runtime_mcp.simulators.opcua_sim import OpcUaSimulator

_OPCUA_NODE_ID_RE = re.compile(
    r"^(?:ns=\d+;(?:[isgb])=.+|i=\d+)$", re.IGNORECASE
)


def is_opcua_node_id(value: str) -> bool:
    """判定字符串是否为显式 OPC UA NodeId（如 ns=3;s=DB1.SafetyOK 或 i=85）。"""
    return _OPCUA_NODE_ID_RE.fullmatch(value.strip()) is not None


def _is_good_status_code(status: Any) -> bool:
    if status is None:
        return False
    is_good_fn = getattr(status, "is_good", None)
    if callable(is_good_fn):
        try:
            res = is_good_fn()
            if type(res) is bool:
                return res
        except Exception:
            return False
    name = getattr(status, "name", None)
    if isinstance(name, str):
        return name == "Good"
    code_val = getattr(status, "value", None)
    if type(code_val) is int:
        return code_val == 0
    return False


def _extract_strict_bool(data_value: Any) -> bool | None:
    """从 OPC UA DataValue 提取严格布尔值；质量码异常或非 bool 一律 fail-closed 返回 None。"""
    if not hasattr(data_value, "StatusCode"):
        return None
    if not _is_good_status_code(getattr(data_value, "StatusCode", None)):
        return None
    val_container = getattr(data_value, "Value", None)
    if val_container is not None and hasattr(val_container, "Value"):
        raw_val: Any = val_container.Value
    elif hasattr(data_value, "value"):
        raw_val = data_value.value
    else:
        return None
    return raw_val if type(raw_val) is bool else None


def node_id_to_tag_name(node_id: str) -> str:
    """将 OPC UA 节点 ID（如 ns=3;s=DB1.MotorSpeed）归一为互锁规则标签名。"""
    stripped = node_id.strip()
    if stripped.lower().startswith("ns="):
        for part in stripped.split(";"):
            if part.lower().startswith("s="):
                return part[2:]
    return stripped


OpcUaSafetyBitReader = Callable[[str], bool | None] | Callable[[str], Awaitable[bool | None]]


class OpcUaDriver(ProtocolDriver):
    """OPC UA 异步驱动（支持离线 OpcUaSimulator 与实时 asyncua）。"""

    protocol = "opcua"

    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        simulator: OpcUaSimulator | None = None,
        safety_bit_reader: OpcUaSafetyBitReader | None = None,
    ) -> None:
        self._settings = settings or RuntimeSettings()
        self._mode = self._settings.driver_mode.strip().lower()
        self._endpoint = approved_opcua_endpoint(settings=self._settings)
        self._simulator = simulator or OpcUaSimulator(endpoint=self._endpoint)
        self._safety_bit_reader = safety_bit_reader

    @property
    def endpoint(self) -> str:
        return self._endpoint

    @property
    def device_id(self) -> str:
        return f"opcua:{self._endpoint}"

    @property
    def simulator(self) -> OpcUaSimulator:
        return self._simulator

    def read_safety_bit_sync(self, bit_name: str) -> bool | None:
        if self._safety_bit_reader is not None:
            try:
                res = self._safety_bit_reader(bit_name)
                if inspect.isawaitable(res):
                    # 异步 reader 由 read_safety_bit_async 处理；若返回协程先关闭防告警
                    if inspect.iscoroutine(res):
                        res.close()
                    return None
                return res if type(res) is bool else None
            except Exception:
                return None

        if self._mode != "simulator":
            return None
        node_id = bit_name if is_opcua_node_id(bit_name) else f"ns=3;s={bit_name}"
        try:
            val, _ = self._simulator.read_node(node_id)
            return val if type(val) is bool else None
        except KeyError:
            return None

    async def read_safety_bit_async(self, bit_name: str) -> bool | None:
        """异步读取安全位（支持注入同步/异步 reader、simulator 及 live asyncua + 质量码检查）。"""
        if self._safety_bit_reader is not None:
            try:
                raw_res = self._safety_bit_reader(bit_name)
                if inspect.isawaitable(raw_res):
                    awaited = await cast(Awaitable[Any], raw_res)
                    return awaited if type(awaited) is bool else None
                return raw_res if type(raw_res) is bool else None
            except Exception:
                return None

        if self._mode == "simulator":
            return self.read_safety_bit_sync(bit_name)

        # live 模式：未映射为显式 OPC UA NodeId 的符号名严格 fail-closed 返回 None
        node_id = bit_name.strip()
        if not is_opcua_node_id(node_id):
            return None

        try:
            require_opcua_endpoint(self._endpoint, settings=self._settings)
            asyncua_mod = importlib.import_module("asyncua")
            async with asyncua_mod.Client(url=self._endpoint) as client:
                node = client.get_node(node_id)
                data_value = await node.read_data_value()
                return _extract_strict_bool(data_value)
        except Exception:
            return None

    async def probe(self, endpoint: str | None = None) -> ProbeResult:
        target_ep = endpoint or self._endpoint
        target = require_opcua_endpoint(target_ep, settings=self._settings)
        if self._mode == "simulator":
            return ProbeResult(
                protocol=self.protocol,
                reachable=True,
                mode="simulator",
                endpoint=target_ep,
                identity={
                    "profile": target.profile,
                    "plc_ip": target.plc_ip,
                    "device_name": target.device_name,
                },
                detail="离线 OPC UA 仿真器就绪",
            )
        try:
            asyncua_mod = importlib.import_module("asyncua")
            async with asyncua_mod.Client(url=target_ep):
                return ProbeResult(
                    protocol=self.protocol,
                    reachable=True,
                    mode="live",
                    endpoint=target_ep,
                    identity={"profile": target.profile, "plc_ip": target.plc_ip},
                    detail="实时 OPC UA 服务器连接正常",
                )
        except Exception as exc:
            return ProbeResult(
                protocol=self.protocol,
                reachable=False,
                mode="live",
                endpoint=target_ep,
                identity={"profile": target.profile, "plc_ip": target.plc_ip},
                detail=str(exc),
            )

    async def read_tag(self, address: str) -> TagReadResult:
        now = datetime.now(UTC).isoformat()
        require_opcua_endpoint(self._endpoint, settings=self._settings)
        if self._mode == "simulator":
            val, dtype = self._simulator.read_node(address)
            return TagReadResult(
                protocol=self.protocol,
                address=address,
                value=val,
                data_type=dtype,
                timestamp=now,
            )
        asyncua_mod = importlib.import_module("asyncua")
        async with asyncua_mod.Client(url=self._endpoint) as client:
            node = client.get_node(address)
            val = await node.read_value()
            return TagReadResult(
                protocol=self.protocol,
                address=address,
                value=val,
                data_type=type(val).__name__,
                timestamp=now,
            )

    async def write_tag(self, address: str, value: Any) -> Any:
        require_opcua_endpoint(self._endpoint, settings=self._settings)
        if self._mode == "simulator":
            self._simulator.write_node(address, value)
            return value
        asyncua_mod = importlib.import_module("asyncua")
        async with asyncua_mod.Client(url=self._endpoint) as client:
            node = client.get_node(address)
            await node.write_value(value)
            return value

    async def browse_nodes(
        self,
        root_node_id: str = "i=85",
        *,
        max_depth: int = 4,
        max_nodes: int = 500,
    ) -> dict[str, Any]:
        """带深度与节点数预算的地址空间浏览，防止大工程 OOM。"""
        safe_depth = max(0, min(max_depth, 8))
        safe_nodes = max(1, min(max_nodes, 2000))
        target = validate_control_target(self._settings)
        require_opcua_endpoint(self._endpoint, target=target)

        if self._mode == "simulator":
            return self._simulator.browse(
                root_node_id, max_depth=safe_depth, max_nodes=safe_nodes
            )

        asyncua_mod = importlib.import_module("asyncua")
        visited: list[dict[str, Any]] = []
        truncated = 0

        async with asyncua_mod.Client(url=self._endpoint) as client:
            async def _walk(node_obj: Any, depth: int) -> None:
                nonlocal truncated
                if len(visited) >= safe_nodes:
                    truncated += 1
                    return
                bname = await node_obj.read_browse_name()
                nclass = await node_obj.read_node_class()
                visited.append(
                    {
                        "node_id": node_obj.nodeid.to_string(),
                        "browse_name": str(bname.Name),
                        "node_class": str(nclass),
                        "depth": depth,
                    }
                )
                children = await node_obj.get_children()
                if depth >= safe_depth:
                    truncated += len(children)
                    return
                for child in children:
                    await _walk(child, depth + 1)

            await _walk(client.get_node(root_node_id), 0)

        return {
            "root": root_node_id,
            "nodes": visited,
            "returned_count": len(visited),
            "truncated_count": truncated,
            "max_depth": safe_depth,
            "max_nodes": safe_nodes,
        }
