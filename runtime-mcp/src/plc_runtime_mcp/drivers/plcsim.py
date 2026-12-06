"""PLCSIM Advanced V8 实例管理驱动（仅限白名单 isolated_plcsim_v21 实例）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from plc_runtime_mcp.config import (
    RuntimeSettings,
    require_control_ip,
    require_plcsim_instance,
    validate_control_target,
)
from plc_runtime_mcp.simulators.s7_sim import S7Simulator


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
    ) -> None:
        self._settings = settings or RuntimeSettings()
        self._mode = self._settings.driver_mode.strip().lower()
        self._sim = s7_simulator or S7Simulator(ip=self._settings.plc_ip)
        self._cpu_type = "S7-1511"

    def status(self, instance_name: str = "") -> PlcsimInstanceStatus:
        target = validate_control_target(self._settings)
        name = instance_name or target.plcsim_instance
        require_plcsim_instance(name, target=target)
        return PlcsimInstanceStatus(
            name=target.plcsim_instance,
            ip=target.plc_ip,
            state=self._sim.cpu_state if self._mode == "simulator" else "UNKNOWN",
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
            }

        if self._mode == "simulator":
            if norm_action == "start":
                self._sim.set_cpu_state("RUN")
            elif norm_action == "stop":
                self._sim.set_cpu_state("STOP")
            elif norm_action == "restore_golden":
                self._sim.set_cpu_state("RUN")
            return {
                "ok": True,
                "mode": "simulator",
                "action": norm_action,
                "instance": resolved_name,
                "ip": resolved_ip,
                "state": self._sim.cpu_state,
            }

        return {
            "ok": False,
            "mode": "live",
            "error": (
                "实时 PLCSIM Advanced V8 控制需要通过已授权的 Windows 仿真环境执行；"
                "请先配置 PLCSIM_ADV_DIR 并在隔离工控机上完成人工验收。"
            ),
        }
