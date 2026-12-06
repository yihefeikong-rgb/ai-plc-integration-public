"""PLCSIM Advanced V8 实例管理驱动（仅限白名单 isolated_plcsim_v21 实例）。"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from plc_runtime_mcp.config import (
    RuntimeSettings,
    require_control_ip,
    require_plcsim_instance,
    validate_control_target,
)
from plc_runtime_mcp.simulators.s7_sim import S7Simulator


@runtime_checkable
class PlcsimBackend(Protocol):
    """PLCSIM Advanced 后端控制抽象（解耦内存仿真器与 Windows PLCSIM Advanced V8）。"""

    def get_status(self, instance_name: str, ip: str) -> str: ...

    def start(self, instance_name: str, ip: str) -> str: ...

    def stop(self, instance_name: str, ip: str) -> str: ...

    def restore_golden(self, instance_name: str, ip: str) -> str: ...


class SimulatorPlcsimBackend:
    """基于 S7Simulator 的离线内存后端。"""

    def __init__(self, simulator: S7Simulator) -> None:
        self._sim = simulator

    def get_status(self, instance_name: str, ip: str) -> str:
        return self._sim.cpu_state

    def start(self, instance_name: str, ip: str) -> str:
        self._sim.set_cpu_state("RUN")
        return self._sim.cpu_state

    def stop(self, instance_name: str, ip: str) -> str:
        self._sim.set_cpu_state("STOP")
        return self._sim.cpu_state

    def restore_golden(self, instance_name: str, ip: str) -> str:
        self._sim.set_cpu_state("RUN")
        return self._sim.cpu_state


class WindowsPlcsimBackend:
    """Windows 实时 PLCSIM Advanced V8 后端（未就绪或非 Windows 一律 fail-closed）。"""

    def __init__(self, settings: RuntimeSettings) -> None:
        self._settings = settings

    def _require_windows_runtime(self) -> Path:
        if sys.platform != "win32":
            raise RuntimeError(
                "实时 PLCSIM Advanced V8 控制仅支持 Windows 宿主环境（fail-closed）"
            )
        adv_dir = self._settings.plcsim_adv_dir.strip()
        if not adv_dir:
            raise RuntimeError(
                "未配置 PLCSIM_ADV_DIR，禁止连接实时 PLCSIM Advanced V8（fail-closed）"
            )
        adv_path = Path(adv_dir)
        if not adv_path.exists():
            raise RuntimeError(
                f"PLCSIM_ADV_DIR 路径不存在: {adv_path}（fail-closed）"
            )
        return adv_path

    def get_status(self, instance_name: str, ip: str) -> str:
        self._require_windows_runtime()
        return "UNKNOWN"

    def start(self, instance_name: str, ip: str) -> str:
        self._require_windows_runtime()
        raise RuntimeError(
            "实时 PLCSIM Advanced V8 控制需要通过已授权的 Windows API 互操作桥执行并完成人工验收。"
        )

    def stop(self, instance_name: str, ip: str) -> str:
        self._require_windows_runtime()
        raise RuntimeError(
            "实时 PLCSIM Advanced V8 控制需要通过已授权的 Windows API 互操作桥执行并完成人工验收。"
        )

    def restore_golden(self, instance_name: str, ip: str) -> str:
        self._require_windows_runtime()
        raise RuntimeError(
            "实时 PLCSIM Advanced V8 快照恢复需要通过已授权的 Windows API 互操作桥执行"
            "并完成人工验收。"
        )


@dataclass
class PlcsimInstanceStatus:
    name: str
    ip: str
    state: str
    cpu_type: str
    mode: str
    golden_available: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ip": self.ip,
            "state": self.state,
            "cpu_type": self.cpu_type,
            "mode": self.mode,
            "golden_available": self.golden_available,
        }


class PlcsimDriver:
    """PLCSIM Advanced 实例生命周期控制（强绑定白名单实例，拒绝越权目标）。"""

    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        s7_simulator: S7Simulator | None = None,
        backend: PlcsimBackend | None = None,
    ) -> None:
        self._settings = settings or RuntimeSettings()
        self._mode = self._settings.driver_mode.strip().lower()
        self._sim = s7_simulator or S7Simulator(ip=self._settings.plc_ip)
        self._cpu_type = "S7-1511"
        if backend is not None:
            self._backend: PlcsimBackend = backend
        elif self._mode == "simulator":
            self._backend = SimulatorPlcsimBackend(self._sim)
        else:
            self._backend = WindowsPlcsimBackend(self._settings)

    def status(self, instance_name: str = "") -> PlcsimInstanceStatus:
        target = validate_control_target(self._settings)
        name = instance_name or target.plcsim_instance
        require_plcsim_instance(name, target=target)
        try:
            state = self._backend.get_status(target.plcsim_instance, target.plc_ip)
        except Exception:
            state = "UNKNOWN"
        return PlcsimInstanceStatus(
            name=target.plcsim_instance,
            ip=target.plc_ip,
            state=state,
            cpu_type=self._cpu_type,
            mode=self._mode,
            golden_available=bool(self._settings.golden_zip_path),
        )

    def control(
        self,
        *,
        action: str,
        instance_name: str = "",
        ip: str = "",
        confirm: bool = False,
    ) -> dict[str, Any]:
        """受控执行 start / stop / restore_golden（未确认时返回预览，不产生副作用）。"""
        target = validate_control_target(self._settings)
        resolved_name = instance_name or target.plcsim_instance
        resolved_ip = ip or target.plc_ip
        require_plcsim_instance(resolved_name, target=target)
        require_control_ip(resolved_ip, target=target)

        norm_action = action.strip().lower()
        if norm_action not in {"start", "stop", "restore_golden"}:
            return {
                "ok": False,
                "error": (
                    f"不支持的 PLCSIM 控制动作: {action!r}"
                    "（允许 start / stop / restore_golden）"
                ),
            }

        if not confirm:
            return {
                "ok": False,
                "preview": True,
                "message": "破坏性仿真控制操作未执行；请核对参数后携带 confirm=True 再次调用。",
                "action": norm_action,
                "instance": resolved_name,
                "ip": resolved_ip,
                "mode": self._mode,
            }

        try:
            if norm_action == "start":
                state = self._backend.start(resolved_name, resolved_ip)
            elif norm_action == "stop":
                state = self._backend.stop(resolved_name, resolved_ip)
            else:
                state = self._backend.restore_golden(resolved_name, resolved_ip)
            return {
                "ok": True,
                "mode": self._mode,
                "action": norm_action,
                "instance": resolved_name,
                "ip": resolved_ip,
                "state": state,
            }
        except Exception as exc:
            return {
                "ok": False,
                "mode": self._mode,
                "action": norm_action,
                "instance": resolved_name,
                "ip": resolved_ip,
                "error": str(exc),
            }
