"""离线 S7 内存仿真器（支持 M/MB/MW/MD/DB 区读写与安全位预置，供 CI 与无硬件开发）。"""

from __future__ import annotations

import struct
import threading
from typing import Any


class S7Simulator:
    """进程内 S7-1500 内存区仿真器（模拟 M 区、DB 块与安全互锁位）。"""

    def __init__(self, *, ip: str = "192.168.0.1", rack: int = 0, slot: int = 1) -> None:
        self.ip = ip
        self.rack = rack
        self.slot = slot
        self._lock = threading.RLock()
        self._merker = bytearray(1024)
        self._dbs: dict[int, bytearray] = {1: bytearray(1024)}
        # 符号安全位（供 SafetyGate require_bits 离线闭环测试）
        self._named_tags: dict[str, Any] = {
            "DB1.SafetyOK": True,
            "DB1.EmergencyStopOff": True,
            "DB1.TemperatureSensorOK": True,
            "DB1.PumpPressureOK": True,
            "DB1.RobotZoneClear": True,
            "DB1.PressGuardClosed": True,
            "DB1.MOTOR_RUN": False,
            "DB1.MotorSpeed": 0,
            "DB1.HeaterPower": 0,
            "DB1.ConveyorSpeed": 0,
            "DB1.PumpSpeed": 0,
            "DB1.ValvePosition": 0,
            "DB1.ESTOP": False,
        }
        self._cpu_state: str = "RUN"

    @property
    def cpu_state(self) -> str:
        with self._lock:
            return self._cpu_state

    def set_cpu_state(self, state: str) -> None:
        with self._lock:
            self._cpu_state = state

    def _ensure_db(self, db_num: int, min_size: int) -> bytearray:
        buf = self._dbs.get(db_num)
        if buf is None:
            buf = bytearray(max(1024, min_size))
            self._dbs[db_num] = buf
        elif len(buf) < min_size:
            buf.extend(bytearray(min_size - len(buf)))
        return buf

    def _ensure_merker(self, min_size: int) -> bytearray:
        if len(self._merker) < min_size:
            self._merker.extend(bytearray(min_size - len(self._merker)))
        return self._merker

    def read_named(self, tag: str) -> Any:
        with self._lock:
            return self._named_tags.get(tag)

    def write_named(self, tag: str, value: Any) -> None:
        with self._lock:
            self._named_tags[tag] = value

    def mb_read(self, start: int, size: int) -> bytearray:
        with self._lock:
            buf = self._ensure_merker(start + size)
            return bytearray(buf[start : start + size])

    def mb_write(self, start: int, data: bytes | bytearray) -> None:
        with self._lock:
            buf = self._ensure_merker(start + len(data))
            buf[start : start + len(data)] = data

    def db_read(self, db_num: int, start: int, size: int) -> bytearray:
        with self._lock:
            buf = self._ensure_db(db_num, start + size)
            return bytearray(buf[start : start + size])

    def db_write(self, db_num: int, start: int, data: bytes | bytearray) -> None:
        with self._lock:
            buf = self._ensure_db(db_num, start + len(data))
            buf[start : start + len(data)] = data

    def read_bit(self, byte_idx: int, bit_idx: int) -> bool:
        data = self.mb_read(byte_idx, 1)
        return bool(data[0] & (1 << bit_idx))

    def write_bit(self, byte_idx: int, bit_idx: int, value: bool) -> None:
        with self._lock:
            data = self.mb_read(byte_idx, 1)
            if value:
                data[0] |= 1 << bit_idx
            else:
                data[0] &= ~(1 << bit_idx) & 0xFF
            self.mb_write(byte_idx, data)

    def read_int16(self, db_num: int, start: int) -> int:
        raw = self.db_read(db_num, start, 2) if db_num else self.mb_read(start, 2)
        return int(struct.unpack(">h", raw)[0])

    def write_int16(self, db_num: int, start: int, value: int) -> None:
        raw = struct.pack(">h", value)
        if db_num:
            self.db_write(db_num, start, raw)
        else:
            self.mb_write(start, raw)

    def read_float32(self, db_num: int, start: int) -> float:
        raw = self.db_read(db_num, start, 4) if db_num else self.mb_read(start, 4)
        return float(struct.unpack(">f", raw)[0])

    def write_float32(self, db_num: int, start: int, value: float) -> None:
        raw = struct.pack(">f", value)
        if db_num:
            self.db_write(db_num, start, raw)
        else:
            self.mb_write(start, raw)
