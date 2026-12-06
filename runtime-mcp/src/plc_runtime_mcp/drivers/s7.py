"""S7 协议驱动（迁移自 s7_adapter.py，强类型 + 目标 IP 强绑定 + 离线仿真器支持）。"""

from __future__ import annotations

import importlib
import math
import re
import threading
from datetime import UTC, datetime
from typing import Any

from plc_runtime_mcp.config import (
    RuntimeSettings,
    require_control_ip,
    validate_control_target,
)
from plc_runtime_mcp.drivers.base import ProbeResult, ProtocolDriver, TagReadResult
from plc_runtime_mcp.simulators.s7_sim import S7Simulator


def canonicalize_s7_address(address: str) -> str:
    normalized = "".join(address.upper().split())
    if not normalized:
        raise ValueError("S7 地址不能为空")
    return normalized


def _parse_non_negative_int(raw: str, field_name: str) -> int:
    if not raw.isdigit():
        raise ValueError(f"{field_name} 必须是非负整数")
    return int(raw)


def parse_s7_address(address: str) -> tuple[str, int, int, int]:
    """解析 S7 地址，返回 (area_type, db_num, start_byte, bit_or_size)。"""
    addr = canonicalize_s7_address(address)
    if addr.startswith("DB"):
        rest = addr[2:]
        parts = rest.split(".", 1)
        if len(parts) != 2:
            raise ValueError(f"不支持的地址格式: {address}")
        db_num = _parse_non_negative_int(parts[0], "DB 编号")
        return _parse_s7_inner(parts[1], db_num)
    return _parse_s7_inner(addr, 0)


def _parse_s7_inner(addr: str, db_num: int) -> tuple[str, int, int, int]:
    if db_num > 0 and addr.startswith("DBX"):
        rest = addr[3:]
        parts = rest.split(".")
        if len(parts) != 2:
            raise ValueError(f"不支持的地址格式: {addr}")
        byte_idx = _parse_non_negative_int(parts[0], "字节地址")
        bit_idx = _parse_non_negative_int(parts[1], "位地址")
        if bit_idx > 7:
            raise ValueError(f"位地址必须在 0-7 之间: {addr}")
        return ("DBX", db_num, byte_idx, bit_idx)
    if addr.startswith("M"):
        rest = addr[1:]
        if "." in rest:
            parts = rest.split(".")
            if len(parts) != 2:
                raise ValueError(f"不支持的地址格式: {addr}")
            byte_idx = _parse_non_negative_int(parts[0], "字节地址")
            bit_idx = _parse_non_negative_int(parts[1], "位地址")
            if bit_idx > 7:
                raise ValueError(f"位地址必须在 0-7 之间: {addr}")
            return ("M", db_num, byte_idx, bit_idx)
        if rest.startswith("W"):
            return ("MW", db_num, _parse_non_negative_int(rest[1:], "字地址"), 2)
        if rest.startswith("D"):
            return ("MD", db_num, _parse_non_negative_int(rest[1:], "双字地址"), 4)
        raw_byte = rest[1:] if rest.startswith("B") else rest
        return ("MB", db_num, _parse_non_negative_int(raw_byte, "字节地址"), 1)
    return ("UNKNOWN", 0, 0, 0)


def s7_address_value_type(address: str) -> str:
    typ, _, _, _ = parse_s7_address(address)
    mapping = {
        "M": "bool",
        "DBX": "bool",
        "MB": "uint8",
        "MW": "int16",
        "MD": "float32",
    }
    if typ not in mapping:
        raise ValueError(f"不支持的地址格式: {address}")
    return mapping[typ]


def _parse_integer(
    value: Any, *, minimum: int, maximum: int, type_name: str
) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{type_name} 不接受布尔值")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str) and re.fullmatch(r"[+-]?\d+", value.strip()):
        parsed = int(value.strip())
    else:
        raise ValueError(f"{type_name} 必须是十进制整数")
    if not minimum <= parsed <= maximum:
        raise ValueError(
            f"{type_name} 超出范围: {parsed}（允许 {minimum}..{maximum}）"
        )
    return parsed


def _parse_float(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("float32 不接受布尔值")
    if isinstance(value, (int, float)):
        parsed = float(value)
    elif isinstance(value, str) and value.strip():
        try:
            parsed = float(value.strip())
        except ValueError as exc:
            raise ValueError("float32 必须是十进制浮点数") from exc
    else:
        raise ValueError("float32 必须是十进制浮点数")
    if not math.isfinite(parsed):
        raise ValueError("float32 必须是有限数值")
    if abs(parsed) > 3.4028235e38:
        raise ValueError("float32 超出范围")
    return parsed


def parse_s7_write_value(address: str, value: Any) -> bool | int | float:
    """按 S7 物理地址严格解析写入值，拒绝隐式类型转换。"""
    value_type = s7_address_value_type(address)
    if value_type == "bool":
        if type(value) is bool:
            return value
        if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
            return value.strip().lower() == "true"
        raise ValueError("bool 仅接受 true 或 false")
    if value_type == "uint8":
        return _parse_integer(value, minimum=0, maximum=255, type_name="uint8")
    if value_type == "int16":
        return _parse_integer(value, minimum=-32768, maximum=32767, type_name="int16")
    return _parse_float(value)


class S7Driver(ProtocolDriver):
    """西门子 S7 驱动（支持离线 S7Simulator 与实时 python-snap7）。"""

    protocol = "s7"

    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        simulator: S7Simulator | None = None,
    ) -> None:
        self._settings = settings or RuntimeSettings()
        self._lock = threading.RLock()
        self._mode = self._settings.driver_mode.strip().lower()
        self._simulator = simulator or S7Simulator(
            ip=self._settings.plc_ip,
            rack=self._settings.s7_rack,
            slot=self._settings.s7_slot,
        )
        self._live_client: Any = None

    @property
    def simulator(self) -> S7Simulator:
        return self._simulator

    @property
    def device_id(self) -> str:
        target = validate_control_target(self._settings)
        return f"s7:{target.plc_ip}:{self._settings.s7_rack}:{self._settings.s7_slot}"

    def _ensure_live_client(self) -> Any:
        with self._lock:
            target = require_control_ip(self._settings.plc_ip, settings=self._settings)
            if self._live_client is not None:
                return self._live_client
            try:
                snap7_mod = importlib.import_module("snap7")
            except ImportError as exc:
                raise RuntimeError(
                    "python-snap7 未安装（请使用 uv sync --extra protocols）"
                ) from exc
            client = snap7_mod.client.Client()
            client.connect(target.plc_ip, self._settings.s7_rack, self._settings.s7_slot)
            self._live_client = client
            return client

    def read_safety_bit_sync(self, bit_name: str) -> bool | None:
        """供 WriteValidator.set_bit_reader 回调使用（同步读取安全位）。"""
        if self._mode == "simulator":
            val = self._simulator.read_named(bit_name)
            if type(val) is bool:
                return val
            try:
                typ, db, start, extra = parse_s7_address(bit_name)
                if typ == "M" and db == 0:
                    return self._simulator.read_bit(start, extra)
                if typ == "DBX" and db > 0:
                    raw = self._simulator.db_read(db, start, 1)
                    return bool(raw[0] & (1 << extra))
            except Exception:
                return None
            return None
        # live 模式支持 M0.x 与 DBx.DBXy.z 位读取；任何异常或未映射地址严格 fail-closed 返回 None
        try:
            typ, db, start, extra = parse_s7_address(bit_name)
            if typ == "M" and db == 0:
                snap7_util = importlib.import_module("snap7.util")
                client = self._ensure_live_client()
                raw = client.mb_read(start, 1)
                bit_val: Any = snap7_util.get_bool(raw, 0, extra)
                return bit_val if type(bit_val) is bool else None
            if typ == "DBX" and db > 0:
                snap7_util = importlib.import_module("snap7.util")
                client = self._ensure_live_client()
                raw = client.db_read(db, start, 1)
                bit_val = snap7_util.get_bool(raw, 0, extra)
                return bit_val if type(bit_val) is bool else None
        except Exception:
            return None
        return None

    async def probe(self) -> ProbeResult:
        target = validate_control_target(self._settings)
        endpoint = f"s7://{target.plc_ip}:{self._settings.s7_rack}/{self._settings.s7_slot}"
        if self._mode == "simulator":
            return ProbeResult(
                protocol=self.protocol,
                reachable=True,
                mode="simulator",
                endpoint=endpoint,
                identity={
                    "profile": target.profile,
                    "plc_ip": target.plc_ip,
                    "cpu_state": self._simulator.cpu_state,
                    "device_name": target.device_name,
                },
                detail="离线 S7 仿真器就绪",
            )
        try:
            self._ensure_live_client()
            return ProbeResult(
                protocol=self.protocol,
                reachable=True,
                mode="live",
                endpoint=endpoint,
                identity={"profile": target.profile, "plc_ip": target.plc_ip},
                detail="实时 S7 PLC 连接正常",
            )
        except Exception as exc:
            return ProbeResult(
                protocol=self.protocol,
                reachable=False,
                mode="live",
                endpoint=endpoint,
                identity={"profile": target.profile, "plc_ip": target.plc_ip},
                detail=str(exc),
            )

    async def read_tag(self, address: str) -> TagReadResult:
        now = datetime.now(UTC).isoformat()
        if self._mode == "simulator":
            named = self._simulator.read_named(address)
            if named is not None:
                dtype = type(named).__name__
                return TagReadResult(
                    protocol=self.protocol,
                    address=address,
                    value=named,
                    data_type=dtype,
                    timestamp=now,
                )
            typ, db, start, extra = parse_s7_address(address)
            if typ == "M":
                if db:
                    raise ValueError(f"不支持 DB 前缀位地址: {address}")
                val: Any = self._simulator.read_bit(start, extra)
                dtype = "bool"
            elif typ == "MB":
                raw = (
                    self._simulator.db_read(db, start, 1)
                    if db
                    else self._simulator.mb_read(start, 1)
                )
                val = int(raw[0])
                dtype = "uint8"
            elif typ == "MW":
                val = self._simulator.read_int16(db, start)
                dtype = "int16"
            elif typ == "MD":
                val = self._simulator.read_float32(db, start)
                dtype = "float32"
            else:
                raise ValueError(f"不支持的地址格式: {address}")
            return TagReadResult(
                protocol=self.protocol,
                address=canonicalize_s7_address(address),
                value=val,
                data_type=dtype,
                timestamp=now,
            )

        client = self._ensure_live_client()
        snap7_util = importlib.import_module("snap7.util")
        typ, db, start, extra = parse_s7_address(address)
        if typ == "M" and not db:
            raw = client.mb_read(start, 1)
            return TagReadResult(
                protocol=self.protocol,
                address=canonicalize_s7_address(address),
                value=bool(snap7_util.get_bool(raw, 0, extra)),
                data_type="bool",
                timestamp=now,
            )
        if typ == "MB":
            raw = client.db_read(db, start, 1) if db else client.mb_read(start, 1)
            return TagReadResult(
                protocol=self.protocol,
                address=canonicalize_s7_address(address),
                value=int(raw[0]),
                data_type="uint8",
                timestamp=now,
            )
        if typ == "MW":
            raw = client.db_read(db, start, 2) if db else client.mb_read(start, 2)
            return TagReadResult(
                protocol=self.protocol,
                address=canonicalize_s7_address(address),
                value=int(snap7_util.get_int(raw, 0)),
                data_type="int16",
                timestamp=now,
            )
        if typ == "MD":
            raw = client.db_read(db, start, 4) if db else client.mb_read(start, 4)
            return TagReadResult(
                protocol=self.protocol,
                address=canonicalize_s7_address(address),
                value=float(snap7_util.get_real(raw, 0)),
                data_type="float32",
                timestamp=now,
            )
        raise ValueError(f"不支持的地址格式: {address}")

    async def write_tag(self, address: str, value: Any) -> Any:
        if self._mode == "simulator":
            if self._simulator.read_named(address) is not None and not re.match(
                r"^(?:DB\d+\.)?M", address.upper()
            ):
                self._simulator.write_named(address, value)
                return value
            parsed = parse_s7_write_value(address, value)
            typ, db, start, extra = parse_s7_address(address)
            if typ == "M":
                if db:
                    raise ValueError(f"不支持 DB 前缀位地址: {address}")
                self._simulator.write_bit(start, extra, bool(parsed))
            elif typ == "MB":
                data = bytearray([int(parsed) & 0xFF])
                if db:
                    self._simulator.db_write(db, start, data)
                else:
                    self._simulator.mb_write(start, data)
            elif typ == "MW":
                self._simulator.write_int16(db, start, int(parsed))
            elif typ == "MD":
                self._simulator.write_float32(db, start, float(parsed))
            else:
                raise ValueError(f"不支持的地址格式: {address}")
            return parsed

        client = self._ensure_live_client()
        snap7_util = importlib.import_module("snap7.util")
        parsed = parse_s7_write_value(address, value)
        typ, db, start, extra = parse_s7_address(address)
        if typ == "M" and not db:
            raw = client.mb_read(start, 1)
            snap7_util.set_bool(raw, 0, extra, bool(parsed))
            client.mb_write(start, 1, raw)
            return parsed
        if typ == "MB":
            raw = bytearray([int(parsed) & 0xFF])
            if db:
                client.db_write(db, start, raw)
            else:
                client.mb_write(start, 1, raw)
            return parsed
        if typ == "MW":
            raw = bytearray(2)
            snap7_util.set_int(raw, 0, int(parsed))
            if db:
                client.db_write(db, start, raw)
            else:
                client.mb_write(start, 2, raw)
            return parsed
        if typ == "MD":
            raw = bytearray(4)
            snap7_util.set_real(raw, 0, float(parsed))
            if db:
                client.db_write(db, start, raw)
            else:
                client.mb_write(start, 4, raw)
            return parsed
        raise ValueError(f"不支持的地址格式: {address}")
