"""离线 Modbus TCP 线圈与保持寄存器仿真器。"""

from __future__ import annotations

import threading


class ModbusSimulator:
    """进程内 Modbus 线圈 / 离散输入 / 保持寄存器 / 输入寄存器仿真器。"""

    def __init__(self, *, host: str = "127.0.0.1", port: int = 502) -> None:
        self.host = host
        self.port = port
        self._lock = threading.RLock()
        self._coils: dict[int, bool] = {0: False, 1: True, 2: True}
        self._discrete_inputs: dict[int, bool] = {0: True, 1: True}
        self._holding_registers: dict[int, int] = {0: 0, 1: 1200, 10: 500}
        self._input_registers: dict[int, int] = {0: 250, 1: 100}

    def read_coils(self, address: int, count: int) -> list[bool]:
        with self._lock:
            return [self._coils.get(address + i, False) for i in range(count)]

    def write_coil(self, address: int, value: bool) -> None:
        with self._lock:
            self._coils[address] = bool(value)

    def read_discrete_inputs(self, address: int, count: int) -> list[bool]:
        with self._lock:
            return [self._discrete_inputs.get(address + i, False) for i in range(count)]

    def read_holding_registers(self, address: int, count: int) -> list[int]:
        with self._lock:
            return [self._holding_registers.get(address + i, 0) for i in range(count)]

    def write_register(self, address: int, value: int) -> None:
        with self._lock:
            self._holding_registers[address] = value & 0xFFFF

    def read_input_registers(self, address: int, count: int) -> list[int]:
        with self._lock:
            return [self._input_registers.get(address + i, 0) for i in range(count)]
