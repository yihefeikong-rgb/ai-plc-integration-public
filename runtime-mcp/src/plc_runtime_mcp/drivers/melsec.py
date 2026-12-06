"""三菱 MC 协议（MELSEC 3E Binary）帧编解码与驱动（完整迁移自 mitsubishi-mcp/mc_protocol.py）。"""

from __future__ import annotations

import asyncio
import re
import struct
from datetime import UTC, datetime
from typing import Any

from plc_runtime_mcp.config import RuntimeSettings
from plc_runtime_mcp.drivers.base import ProbeResult, ProtocolDriver, TagReadResult
from plc_runtime_mcp.simulators.melsec_sim import MelsecSimulator

SUBHEADER_REQ = 0x5000
SUBHEADER_RESP = 0xD000
NETWORK_NO = 0x00
PC_NO = 0xFF
DEST_IO = 0x03FF
DEST_STATION = 0x00

RESP_HEADER_LEN = 9
MONITOR_TIMER = 0x0010
MAX_DEVICE_OFFSET = 0xFFFFFF

CMD_BATCH_READ = 0x0401
CMD_BATCH_WRITE = 0x1401
SUBCMD_WORD = 0x0000
SUBCMD_BIT = 0x0001

DEVICE_CODES: dict[str, int] = {
    "M": 0x90,
    "X": 0x9C,
    "Y": 0x9D,
    "D": 0xA8,
    "L": 0x92,
    "B": 0xA0,
    "W": 0xB4,
    "T": 0xC2,
    "TN": 0xC4,
    "C": 0xC5,
    "CN": 0xC6,
    "S": 0x98,
    "V": 0x9A,
    "F": 0x97,
    "Z": 0xCC,
    "ZR": 0xB0,
    "R": 0xAF,
    "SW": 0xB5,
}

_BIT_DEVICE_NAMES: frozenset[str] = frozenset(
    {"M", "X", "Y", "L", "B", "T", "C", "S", "V", "F"}
)
_BIT_DEVICE_CODES: frozenset[int] = frozenset(
    DEVICE_CODES[dev] for dev in _BIT_DEVICE_NAMES
)


class MCFrameError(Exception):
    """三菱 MC 3E Binary 协议帧格式或设备地址异常。"""


def _parse_offset(dev: str, offset_str: str, *, series: str = "FX") -> int:
    norm_series = series.upper()
    if norm_series not in {"FX", "Q"}:
        raise MCFrameError(f"不支持的 PLC 系列: {series} (支持 FX / Q)")
    if dev in {"X", "Y"}:
        if norm_series == "FX":
            if any(ch not in "01234567" for ch in offset_str):
                raise MCFrameError(
                    f"无效的 {dev} 设备编号: {dev}{offset_str} "
                    "(FX 系列 X/Y 为八进制编号，仅允许数字 0-7)"
                )
            return int(offset_str, 8)
        if any(ch not in "0123456789" for ch in offset_str):
            raise MCFrameError(
                f"无效的 {dev} 设备编号: {dev}{offset_str} "
                "(Q 系列 X/Y 为十六进制编号，仅允许数字 0-9)"
            )
        return int(offset_str, 16)
    try:
        return int(offset_str, 10)
    except ValueError as exc:
        raise MCFrameError(
            f"无效的 {dev} 设备编号: {dev}{offset_str} (设备编号应为十进制数字)"
        ) from exc


def parse_mc_device(addr: str, *, series: str = "FX") -> tuple[int, int]:
    """解析设备地址，如 'D100' -> (0xA8, 100)，FX 下 'X10' -> (0x9C, 8)。"""
    match = re.match(r"^([A-Z]+)(\d+)$", addr.upper())
    if not match:
        raise MCFrameError(f"无效地址: {addr}")
    dev, offset_str = match.group(1), match.group(2)
    code = DEVICE_CODES.get(dev)
    if code is None:
        raise MCFrameError(f"不支持的设备类型: {dev}")
    offset = _parse_offset(dev, offset_str, series=series)
    if offset > MAX_DEVICE_OFFSET:
        raise MCFrameError(
            f"设备编号超出 3 字节可编码范围: {dev}{offset_str} (最大 {MAX_DEVICE_OFFSET})"
        )
    return code, offset


def is_bit_device(addr: str) -> bool:
    prefix = addr.upper().rstrip("0123456789")
    return prefix in _BIT_DEVICE_NAMES


def _build_header(data_length: int) -> bytes:
    return struct.pack(
        "<HBBHBH",
        SUBHEADER_REQ,
        NETWORK_NO,
        PC_NO,
        DEST_IO,
        DEST_STATION,
        data_length,
    )


def _check_response_len(data: bytes) -> None:
    declared = int(struct.unpack("<H", data[7:9])[0])
    actual = len(data) - RESP_HEADER_LEN
    if declared != actual:
        raise MCFrameError(f"响应数据长度不匹配: 声明 {declared} 字节, 实际 {actual} 字节")


def build_read_request(addr: str, count: int = 1, *, series: str = "FX") -> bytes:
    if not 1 <= count <= 0xFFFF:
        raise MCFrameError(f"读取点数超出范围: {count} (允许 1 ~ 65535)")
    code, offset = parse_mc_device(addr, series=series)
    subcmd = SUBCMD_BIT if code in _BIT_DEVICE_CODES else SUBCMD_WORD
    body = (
        struct.pack("<HHH", MONITOR_TIMER, CMD_BATCH_READ, subcmd)
        + struct.pack("<I", offset)[:3]
        + struct.pack("<BH", code, count)
    )
    return _build_header(len(body)) + body


def build_write_request(addr: str, value: int, *, series: str = "FX") -> bytes:
    code, offset = parse_mc_device(addr, series=series)
    if code == DEVICE_CODES["X"]:
        raise MCFrameError(f"X 输入设备只读，禁止写入: {addr}")
    is_bit = code in _BIT_DEVICE_CODES
    subcmd = SUBCMD_BIT if is_bit else SUBCMD_WORD
    body = (
        struct.pack("<HHH", MONITOR_TIMER, CMD_BATCH_WRITE, subcmd)
        + struct.pack("<I", offset)[:3]
        + struct.pack("<BH", code, 1)
    )
    if is_bit:
        body += struct.pack("<B", 0x10 if value else 0x00)
    else:
        if isinstance(value, bool) or not (-0x8000 <= value <= 0xFFFF):
            raise MCFrameError(
                f"字写入值超出 16 位范围: {value!r} (允许整数 -32768 ~ 65535)"
            )
        body += struct.pack("<H", value & 0xFFFF)
    return _build_header(len(body)) + body


def parse_read_response(data: bytes, addr: str) -> list[int]:
    if len(data) < RESP_HEADER_LEN + 2:
        raise MCFrameError(f"响应过短: {len(data)} bytes (最少 {RESP_HEADER_LEN + 2})")
    subheader = int(struct.unpack("<H", data[0:2])[0])
    if subheader != SUBHEADER_RESP:
        raise MCFrameError(f"无效响应子头: 0x{subheader:04X} (期望 0xD000)")
    _check_response_len(data)
    end_code = int(struct.unpack("<H", data[RESP_HEADER_LEN : RESP_HEADER_LEN + 2])[0])
    if end_code != 0:
        raise MCFrameError(f"PLC 返回错误码: 0x{end_code:04X}")

    payload = data[RESP_HEADER_LEN + 2 :]
    if is_bit_device(addr):
        result: list[int] = []
        for byte in payload:
            result.append(byte & 0x01)
            result.append((byte >> 4) & 0x01)
        return result
    if len(payload) % 2 != 0:
        raise MCFrameError(f"字数据长度异常: {len(payload)} 字节")
    return [int(v) for v in struct.unpack(f"<{len(payload) // 2}H", payload)]


def parse_write_response(data: bytes) -> bool:
    if len(data) < RESP_HEADER_LEN + 2:
        raise MCFrameError(f"响应过短: {len(data)} bytes (最少 {RESP_HEADER_LEN + 2})")
    subheader = int(struct.unpack("<H", data[0:2])[0])
    if subheader != SUBHEADER_RESP:
        raise MCFrameError(f"无效响应子头: 0x{subheader:04X} (期望 0xD000)")
    _check_response_len(data)
    end_code = int(struct.unpack("<H", data[RESP_HEADER_LEN : RESP_HEADER_LEN + 2])[0])
    if end_code != 0:
        raise MCFrameError(f"写入错误码: 0x{end_code:04X}")
    return True


class MelsecDriver(ProtocolDriver):
    """三菱 MELSEC 3E Binary 驱动（支持离线 MelsecSimulator 与 TCP 实时连接）。"""

    protocol = "melsec"

    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        simulator: MelsecSimulator | None = None,
    ) -> None:
        self._settings = settings or RuntimeSettings()
        self._mode = self._settings.driver_mode.strip().lower()
        self._series = self._settings.melsec_series.strip().upper()
        self._simulator = simulator or MelsecSimulator(
            host=self._settings.melsec_host, port=self._settings.melsec_port
        )

    @property
    def device_id(self) -> str:
        return f"melsec:{self._settings.melsec_host}:{self._settings.melsec_port}"

    async def _exchange(self, frame: bytes) -> bytes:
        if self._mode == "simulator":
            return self._simulator.handle_frame(frame)
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(
                self._settings.melsec_host, self._settings.melsec_port
            ),
            timeout=3.0,
        )
        try:
            writer.write(frame)
            await writer.drain()
            header = await asyncio.wait_for(reader.readexactly(RESP_HEADER_LEN), timeout=3.0)
            data_len = int(struct.unpack("<H", header[7:9])[0])
            body = await asyncio.wait_for(reader.readexactly(data_len), timeout=3.0)
            return header + body
        finally:
            writer.close()
            await writer.wait_closed()

    async def probe(self) -> ProbeResult:
        ep = f"melsec://{self._settings.melsec_host}:{self._settings.melsec_port}"
        try:
            req = build_read_request("D0", 1, series=self._series)
            resp = await self._exchange(req)
            parse_read_response(resp, "D0")
            return ProbeResult(
                protocol=self.protocol,
                reachable=True,
                mode=self._mode,
                endpoint=ep,
                identity={"series": self._series},
                detail="MELSEC 3E Binary 探测正常",
            )
        except Exception as exc:
            return ProbeResult(
                protocol=self.protocol,
                reachable=False,
                mode=self._mode,
                endpoint=ep,
                identity={"series": self._series},
                detail=str(exc),
            )

    async def read_tag(self, address: str) -> TagReadResult:
        req = build_read_request(address, 1, series=self._series)
        resp = await self._exchange(req)
        values = parse_read_response(resp, address)
        val = bool(values[0]) if is_bit_device(address) and values else (values[0] if values else 0)
        return TagReadResult(
            protocol=self.protocol,
            address=address.upper(),
            value=val,
            data_type="bool" if is_bit_device(address) else "uint16",
            timestamp=datetime.now(UTC).isoformat(),
        )

    async def write_tag(self, address: str, value: Any) -> Any:
        int_val = int(value) if not isinstance(value, bool) else (1 if value else 0)
        req = build_write_request(address, int_val, series=self._series)
        resp = await self._exchange(req)
        parse_write_response(resp)
        return bool(int_val) if is_bit_device(address) else int_val
