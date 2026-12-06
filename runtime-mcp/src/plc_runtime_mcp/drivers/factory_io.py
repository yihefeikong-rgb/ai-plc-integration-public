"""Factory I/O 联机状态只读探测驱动。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from plc_runtime_mcp.config import RuntimeSettings


class FactoryIoDriver:
    """只读探测 Factory I/O 联机/安装配置状态（绝不主动启动 GUI 进程）。"""

    def __init__(self, *, settings: RuntimeSettings | None = None) -> None:
        self._settings = settings or RuntimeSettings()

    def status(self) -> dict[str, Any]:
        mode = self._settings.driver_mode.strip().lower()
        install_dir = self._settings.factory_io_dir.strip()
        exe_exists = bool(install_dir and (Path(install_dir) / "Factory IO.exe").exists())
        return {
            "mode": mode,
            "connected": mode == "simulator",
            "install_dir_configured": bool(install_dir),
            "executable_found": exe_exists,
            "detail": (
                "离线仿真模式（模拟 Factory I/O 联机就绪）"
                if mode == "simulator"
                else "只读探测模式（未主动拉起 Factory I/O 进程）"
            ),
        }
