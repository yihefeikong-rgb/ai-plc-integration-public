"""OPC UA 协议驱动（端点强绑定 + 地址空间预算浏览 + 离线仿真器支持）。"""

from __future__ import annotations

import importlib
from datetime import UTC, datetime
from typing import Any

from plc_runtime_mcp.config import (
    RuntimeSettings,
    approved_opcua_endpoint,
    require_opcua_endpoint,
    validate_control_target,
)
from plc_runtime_mcp.drivers.base import ProbeResult, ProtocolDriver, TagReadResult
from plc_runtime_mcp.simulators.opcua_sim import OpcUaSimulator


def node_id_to_tag_name(node_id: str) -> str:
    """将 OPC UA 节点 ID（如 ns=3;s=DB1.MotorSpeed）归一为互锁规则标签名。"""
    stripped = node_id.strip()
    if stripped.lower().startswith("ns="):
        for part in stripped.split(";"):
            if part.lower().startswith("s="):
                return part[2:]
    return stripped


class OpcUaDriver(ProtocolDriver):
    """OPC UA 异步驱动（支持离线 OpcUaSimulator 与实时 asyncua）。"""

    protocol = "opcua"

    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        simulator: OpcUaSimulator | None = None,
    ) -> None:
        self._settings = settings or RuntimeSettings()
        self._mode = self._settings.driver_mode.strip().lower()
        self._endpoint = approved_opcua_endpoint(settings=self._settings)
        self._simulator = simulator or OpcUaSimulator(endpoint=self._endpoint)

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
        if self._mode != "simulator":
            return None
        node_id = bit_name if bit_name.startswith("ns=") else f"ns=3;s={bit_name}"
        try:
            val, _ = self._simulator.read_node(node_id)
            return bool(val) if isinstance(val, bool) else None
        except KeyError:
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
