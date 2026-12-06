"""Modbus TCP 协议驱动（0..65535 边界校验 + 离线仿真器支持）。"""

from __future__ import annotations

import importlib
from datetime import UTC, datetime
from typing import Any

from plc_runtime_mcp.config import RuntimeSettings
from plc_runtime_mcp.drivers.base import ProbeResult, ProtocolDriver, TagReadResult
from plc_runtime_mcp.simulators.modbus_sim import ModbusSimulator

MODBUS_MAX_ADDRESS = 0xFFFF
MODBUS_MAX_READ_REGISTERS = 125
MODBUS_MAX_READ_BITS = 2000


def parse_modbus_address(address: str) -> tuple[str, int]:
    """解析 Modbus 地址文本（如 coil:0 / hr:10 / ir:1 / di:0）。"""
    cleaned = address.strip().lower()
    if ":" not in cleaned:
        raise ValueError(f"Modbus 地址必须为 '<kind>:<offset>' 格式（如 coil:0、hr:10）: {address}")
    kind, raw_offset = cleaned.split(":", 1)
    kind_aliases = {
        "coil": "coil",
        "c": "coil",
        "di": "di",
        "discrete": "di",
        "hr": "hr",
        "register": "hr",
        "reg": "hr",
        "ir": "ir",
        "input_register": "ir",
    }
    norm_kind = kind_aliases.get(kind)
    if norm_kind is None:
        raise ValueError(f"不支持的 Modbus 区域: {kind}")
    if not raw_offset.isdigit():
        raise ValueError(f"Modbus 地址偏移必须为非负整数: {address}")
    offset = int(raw_offset)
    if not 0 <= offset <= MODBUS_MAX_ADDRESS:
        raise ValueError(f"Modbus 地址必须在 0..{MODBUS_MAX_ADDRESS} 范围内: {offset}")
    return norm_kind, offset


def validate_modbus_write_value(kind: str, value: Any) -> bool | int:
    if kind == "coil":
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        raise ValueError("Modbus 线圈值必须是布尔值（True/False 或 0/1）")
    if kind == "hr":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("Modbus 保持寄存器值必须是整数")
        if not 0 <= value <= 0xFFFF:
            raise ValueError("Modbus 保持寄存器值必须在 0..65535 范围内")
        return value
    raise ValueError(f"Modbus 区域 {kind} 为只读，禁止写入")


class ModbusDriver(ProtocolDriver):
    """Modbus TCP 驱动（支持离线 ModbusSimulator 与实时 pymodbus）。"""

    protocol = "modbus"

    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        simulator: ModbusSimulator | None = None,
    ) -> None:
        self._settings = settings or RuntimeSettings()
        self._mode = self._settings.driver_mode.strip().lower()
        self._simulator = simulator or ModbusSimulator(
            host=self._settings.modbus_host, port=self._settings.modbus_port
        )

    @property
    def device_id(self) -> str:
        return f"modbus:{self._settings.modbus_host}:{self._settings.modbus_port}"

    @property
    def simulator(self) -> ModbusSimulator:
        return self._simulator

    async def probe(self) -> ProbeResult:
        ep = f"modbus://{self._settings.modbus_host}:{self._settings.modbus_port}"
        if self._mode == "simulator":
            return ProbeResult(
                protocol=self.protocol,
                reachable=True,
                mode="simulator",
                endpoint=ep,
                identity={"host": self._settings.modbus_host, "port": self._settings.modbus_port},
                detail="离线 Modbus TCP 仿真器就绪",
            )
        try:
            pymodbus_client = importlib.import_module("pymodbus.client")
            client = pymodbus_client.ModbusTcpClient(
                self._settings.modbus_host,
                port=self._settings.modbus_port,
                timeout=3.0,
                retries=0,
            )
            connected = bool(client.connect())
            client.close()
            return ProbeResult(
                protocol=self.protocol,
                reachable=connected,
                mode="live",
                endpoint=ep,
                identity={"host": self._settings.modbus_host, "port": self._settings.modbus_port},
                detail="Modbus TCP 连接正常" if connected else "Modbus TCP 无法连接",
            )
        except Exception as exc:
            return ProbeResult(
                protocol=self.protocol,
                reachable=False,
                mode="live",
                endpoint=ep,
                identity={"host": self._settings.modbus_host, "port": self._settings.modbus_port},
                detail=str(exc),
            )

    async def read_tag(self, address: str) -> TagReadResult:
        kind, offset = parse_modbus_address(address)
        now = datetime.now(UTC).isoformat()
        if self._mode == "simulator":
            if kind == "coil":
                val: Any = self._simulator.read_coils(offset, 1)[0]
                dtype = "bool"
            elif kind == "di":
                val = self._simulator.read_discrete_inputs(offset, 1)[0]
                dtype = "bool"
            elif kind == "hr":
                val = self._simulator.read_holding_registers(offset, 1)[0]
                dtype = "uint16"
            else:
                val = self._simulator.read_input_registers(offset, 1)[0]
                dtype = "uint16"
            return TagReadResult(
                protocol=self.protocol,
                address=f"{kind}:{offset}",
                value=val,
                data_type=dtype,
                timestamp=now,
            )

        pymodbus_client = importlib.import_module("pymodbus.client")
        client = pymodbus_client.ModbusTcpClient(
            self._settings.modbus_host,
            port=self._settings.modbus_port,
            timeout=3.0,
            retries=0,
        )
        try:
            if not client.connect():
                raise ConnectionError("Modbus TCP 连接失败")
            if kind == "coil":
                resp = client.read_coils(offset, count=1)
                val, dtype = bool(resp.bits[0]), "bool"
            elif kind == "di":
                resp = client.read_discrete_inputs(offset, count=1)
                val, dtype = bool(resp.bits[0]), "bool"
            elif kind == "hr":
                resp = client.read_holding_registers(offset, count=1)
                val, dtype = int(resp.registers[0]), "uint16"
            else:
                resp = client.read_input_registers(offset, count=1)
                val, dtype = int(resp.registers[0]), "uint16"
            return TagReadResult(
                protocol=self.protocol,
                address=f"{kind}:{offset}",
                value=val,
                data_type=dtype,
                timestamp=now,
            )
        finally:
            client.close()

    async def write_tag(self, address: str, value: Any) -> Any:
        kind, offset = parse_modbus_address(address)
        checked = validate_modbus_write_value(kind, value)
        if self._mode == "simulator":
            if kind == "coil":
                self._simulator.write_coil(offset, bool(checked))
            else:
                self._simulator.write_register(offset, int(checked))
            return checked

        pymodbus_client = importlib.import_module("pymodbus.client")
        client = pymodbus_client.ModbusTcpClient(
            self._settings.modbus_host,
            port=self._settings.modbus_port,
            timeout=3.0,
            retries=0,
        )
        try:
            if not client.connect():
                raise ConnectionError("Modbus TCP 连接失败")
            if kind == "coil":
                resp = client.write_coil(offset, bool(checked))
            else:
                resp = client.write_register(offset, int(checked))
            if resp.isError():
                raise RuntimeError(f"Modbus 写入返回错误: {resp}")
            return checked
        finally:
            client.close()
