"""多协议 PLC 驱动抽象基类与统一数据结构。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


@dataclass(frozen=True)
class TagReadResult:
    protocol: str
    address: str
    value: Any
    data_type: str
    quality: str = "GOOD"
    timestamp: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol": self.protocol,
            "address": self.address,
            "value": self.value,
            "data_type": self.data_type,
            "quality": self.quality,
            "timestamp": self.timestamp or datetime.now(UTC).isoformat(),
        }


@dataclass(frozen=True)
class ProbeResult:
    protocol: str
    reachable: bool
    mode: str
    endpoint: str
    identity: dict[str, Any]
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol": self.protocol,
            "reachable": self.reachable,
            "mode": self.mode,
            "endpoint": self.endpoint,
            "identity": dict(self.identity),
            "detail": self.detail,
        }


class ProtocolDriver(ABC):
    """PLC 协议驱动统一接口。"""

    protocol: str

    @abstractmethod
    async def probe(self) -> ProbeResult:
        """探测协议连通性与目标身份。"""

    @abstractmethod
    async def read_tag(self, address: str) -> TagReadResult:
        """读取单个变量/寄存器/地址。"""

    @abstractmethod
    async def write_tag(self, address: str, value: Any) -> Any:
        """底层写入单个变量（仅应由 SafetyGate 放行后调用）。"""
