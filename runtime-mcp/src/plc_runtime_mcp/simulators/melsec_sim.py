"""离线三菱 MELSEC 3E Binary 协议仿真器（完整解析并应答 3E Binary 帧）。"""

from __future__ import annotations

import struct
import threading


class MelsecSimulator:
    """进程内三菱 PLC（FX / Q 系列）3E Binary 帧回环仿真器。"""

    def __init__(self, *, host: str = "127.0.0.1", port: int = 5000) -> None:
        self.host = host
        self.port = port
        self._lock = threading.RLock()
        # key: (dev_code, offset) -> int
        self._memory: dict[tuple[int, int], int] = {
            (0xA8, 100): 42,  # D100
            (0x90, 100): 1,   # M100
        }

    def handle_frame(self, request: bytes) -> bytes:
        """处理 3E Binary 请求帧并返回标准 3E Binary 响应帧。"""
        if len(request) < 21:
            return self._build_response(0xC051, b"")

        cmd, subcmd = struct.unpack("<HH", request[11:15])
        offset = int.from_bytes(request[15:18], "little")
        dev_code = request[18]
        count = struct.unpack("<H", request[19:21])[0]
        is_bit = subcmd == 0x0001

        with self._lock:
            if cmd == 0x0401:  # Batch Read
                if is_bit:
                    byte_count = (count + 1) // 2
                    raw = bytearray(byte_count)
                    for i in range(count):
                        bit = self._memory.get((dev_code, offset + i), 0) & 1
                        raw[i // 2] |= bit << ((i % 2) * 4)
                    return self._build_response(0, bytes(raw))
                payload = b"".join(
                    struct.pack("<H", self._memory.get((dev_code, offset + i), 0) & 0xFFFF)
                    for i in range(count)
                )
                return self._build_response(0, payload)

            if cmd == 0x1401:  # Batch Write
                if is_bit:
                    if len(request) < 22:
                        return self._build_response(0xC051, b"")
                    self._memory[(dev_code, offset)] = 1 if (request[21] & 0x10) else 0
                    return self._build_response(0, b"")
                if len(request) < 23:
                    return self._build_response(0xC051, b"")
                val = struct.unpack("<H", request[21:23])[0]
                self._memory[(dev_code, offset)] = val
                return self._build_response(0, b"")

        return self._build_response(0xC059, b"")

    @staticmethod
    def _build_response(end_code: int, payload: bytes) -> bytes:
        data_len = 2 + len(payload)
        header = struct.pack(
            "<HBBHBHH",
            0xD000,
            0x00,
            0xFF,
            0x03FF,
            0x00,
            data_len,
            end_code,
        )
        return header + payload
