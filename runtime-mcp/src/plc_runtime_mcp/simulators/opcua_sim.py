"""离线 OPC UA 地址空间与变量仿真器（支持节点浏览预算与截断计数）。"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any


@dataclass
class SimOpcUaNode:
    node_id: str
    browse_name: str
    node_class: str = "Variable"
    data_type: str = "Double"
    value: Any = None
    children: list[str] = field(default_factory=list[str])


class OpcUaSimulator:
    """进程内 OPC UA 地址空间仿真器。"""

    def __init__(self, *, endpoint: str = "opc.tcp://192.168.0.1:4840") -> None:
        self.endpoint = endpoint
        self._lock = threading.RLock()
        self._nodes: dict[str, SimOpcUaNode] = {}
        self._seed_default_tree()

    def _seed_default_tree(self) -> None:
        self._nodes = {
            "i=85": SimOpcUaNode(
                node_id="i=85",
                browse_name="Objects",
                node_class="Object",
                data_type="",
                children=["ns=3;s=PLC_1"],
            ),
            "ns=3;s=PLC_1": SimOpcUaNode(
                node_id="ns=3;s=PLC_1",
                browse_name="PLC_1",
                node_class="Object",
                data_type="",
                children=["ns=3;s=DB1"],
            ),
            "ns=3;s=DB1": SimOpcUaNode(
                node_id="ns=3;s=DB1",
                browse_name="DB1",
                node_class="Object",
                data_type="",
                children=[
                    "ns=3;s=DB1.SafetyOK",
                    "ns=3;s=DB1.EmergencyStopOff",
                    "ns=3;s=DB1.MotorSpeed",
                    "ns=3;s=DB1.HeaterPower",
                    "ns=3;s=DB1.ConveyorSpeed",
                    "ns=3;s=DB1.MOTOR_RUN",
                    "ns=3;s=DB1.ESTOP",
                ],
            ),
            "ns=3;s=DB1.SafetyOK": SimOpcUaNode(
                node_id="ns=3;s=DB1.SafetyOK",
                browse_name="SafetyOK",
                data_type="Boolean",
                value=True,
            ),
            "ns=3;s=DB1.EmergencyStopOff": SimOpcUaNode(
                node_id="ns=3;s=DB1.EmergencyStopOff",
                browse_name="EmergencyStopOff",
                data_type="Boolean",
                value=True,
            ),
            "ns=3;s=DB1.MotorSpeed": SimOpcUaNode(
                node_id="ns=3;s=DB1.MotorSpeed",
                browse_name="MotorSpeed",
                data_type="Int16",
                value=0,
            ),
            "ns=3;s=DB1.HeaterPower": SimOpcUaNode(
                node_id="ns=3;s=DB1.HeaterPower",
                browse_name="HeaterPower",
                data_type="Float",
                value=0.0,
            ),
            "ns=3;s=DB1.ConveyorSpeed": SimOpcUaNode(
                node_id="ns=3;s=DB1.ConveyorSpeed",
                browse_name="ConveyorSpeed",
                data_type="Int16",
                value=0,
            ),
            "ns=3;s=DB1.MOTOR_RUN": SimOpcUaNode(
                node_id="ns=3;s=DB1.MOTOR_RUN",
                browse_name="MOTOR_RUN",
                data_type="Boolean",
                value=False,
            ),
            "ns=3;s=DB1.ESTOP": SimOpcUaNode(
                node_id="ns=3;s=DB1.ESTOP",
                browse_name="ESTOP",
                data_type="Boolean",
                value=False,
            ),
        }

    def add_node(self, node: SimOpcUaNode, *, parent_id: str | None = None) -> None:
        with self._lock:
            self._nodes[node.node_id] = node
            if parent_id and parent_id in self._nodes:
                parent = self._nodes[parent_id]
                if node.node_id not in parent.children:
                    parent.children.append(node.node_id)

    def read_node(self, node_id: str) -> tuple[Any, str]:
        with self._lock:
            node = self._nodes.get(node_id)
            if node is None:
                raise KeyError(f"OPC UA 节点不存在: {node_id}")
            return node.value, node.data_type

    def write_node(self, node_id: str, value: Any) -> None:
        with self._lock:
            node = self._nodes.get(node_id)
            if node is None:
                raise KeyError(f"OPC UA 节点不存在: {node_id}")
            node.value = value

    def browse(
        self,
        root_node_id: str = "i=85",
        *,
        max_depth: int = 4,
        max_nodes: int = 500,
    ) -> dict[str, Any]:
        """按节点数预算与深度上限遍历地址空间，返回结构化节点列表与截断计数。"""
        with self._lock:
            if root_node_id not in self._nodes:
                raise KeyError(f"OPC UA 根节点不存在: {root_node_id}")

            visited: list[dict[str, Any]] = []
            truncated = 0

            def _walk(nid: str, depth: int) -> None:
                nonlocal truncated
                node = self._nodes.get(nid)
                if node is None:
                    return
                if len(visited) >= max_nodes:
                    truncated += 1
                    return
                visited.append(
                    {
                        "node_id": node.node_id,
                        "browse_name": node.browse_name,
                        "node_class": node.node_class,
                        "data_type": node.data_type,
                        "depth": depth,
                    }
                )
                if depth >= max_depth:
                    truncated += len(node.children)
                    return
                for child_id in node.children:
                    _walk(child_id, depth + 1)

            _walk(root_node_id, 0)
            return {
                "root": root_node_id,
                "nodes": visited,
                "returned_count": len(visited),
                "truncated_count": truncated,
                "max_depth": max_depth,
                "max_nodes": max_nodes,
            }
