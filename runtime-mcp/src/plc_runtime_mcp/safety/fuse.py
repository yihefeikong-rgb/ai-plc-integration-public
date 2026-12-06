"""统一连续异常自动熔断器（原子持久化 + 状态损坏 fail-closed + 审计链同步）。"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from plc_runtime_mcp.config import parse_max_consecutive_errors
from plc_runtime_mcp.safety.confirmation import ConfirmationError, ConfirmationService
from plc_runtime_mcp.safety.hmac_audit import AuditLogger

_logger = logging.getLogger(__name__)


@dataclass
class FuseStatus:
    tripped: bool
    consecutive_errors: int
    max_errors: int
    trip_reason: str
    trip_time: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tripped": self.tripped,
            "consecutive_errors": self.consecutive_errors,
            "max_errors": self.max_errors,
            "trip_reason": self.trip_reason,
            "trip_time": self.trip_time,
        }


class PersistentFuse:
    """全局写入熔断器（收口原 opcua_safety / validator / modbus 熔断逻辑）。

    安全特性：
    - 非法 max_errors 配置 fail-closed 回退为 1；
    - 磁盘状态文件采用 tmp + os.replace 原子替换；
    - 状态文件损坏或不可读时按已熔断处理（fail-closed）；
    - 熔断/复位事件强制同步写入 HMAC 审计链；
    - 复位必须提供有效的一次性人工确认令牌（绑定 target="safety.fuse_reset"）。
    """

    def __init__(
        self,
        state_file: Path | str,
        *,
        max_errors: int | str = 3,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        self._state_file = Path(state_file)
        self._lock = threading.RLock()
        self._audit = audit_logger
        self._max_errors = parse_max_consecutive_errors(max_errors)
        self._tripped = False
        self._consecutive_errors = 0
        self._trip_reason = ""
        self._trip_time: str | None = None
        self._load_state()

    @property
    def state_file(self) -> Path:
        return self._state_file

    @property
    def is_tripped(self) -> bool:
        with self._lock:
            return self._tripped

    @property
    def consecutive_errors(self) -> int:
        with self._lock:
            return self._consecutive_errors

    @property
    def max_errors(self) -> int:
        with self._lock:
            return self._max_errors

    def status(self) -> FuseStatus:
        with self._lock:
            return FuseStatus(
                tripped=self._tripped,
                consecutive_errors=self._consecutive_errors,
                max_errors=self._max_errors,
                trip_reason=self._trip_reason,
                trip_time=self._trip_time,
            )

    def _load_state(self) -> None:
        if not self._state_file.exists():
            return
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("熔断状态不是 JSON 对象")
            data = cast(dict[str, Any], raw)
            self._tripped = bool(data.get("tripped", False))
            self._consecutive_errors = int(data.get("consecutive_errors", 0))
            stored_max: Any = data.get("max_errors", self._max_errors)
            self._max_errors = parse_max_consecutive_errors(stored_max)
            self._trip_reason = str(data.get("trip_reason", ""))
            raw_time: Any = data.get("trip_time")
            self._trip_time = str(raw_time) if raw_time is not None else None
        except Exception as exc:
            _logger.error("熔断状态文件损坏，按已熔断处理（fail-closed）: %s", exc)
            self._tripped = True
            self._trip_reason = (
                "熔断状态文件损坏，按已熔断处理（fail-closed，需人工 reset_fuse）"
            )
            self._trip_time = datetime.now(UTC).isoformat()

    def _save_state(self) -> None:
        tmp_path = self._state_file.with_name(self._state_file.name + ".tmp")
        payload = self.status().to_dict()
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(tmp_path, self._state_file)
        except OSError as exc:
            _logger.error("熔断状态持久化失败: %s", exc)
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)

    def _emit_audit(
        self, action: str, reason: str, *, operator: str, success: bool
    ) -> None:
        if self._audit is None:
            return
        try:
            self._audit.log(
                action,
                "safety.fuse",
                reason,
                operator=operator or "system",
                success=success,
                detail=reason,
            )
        except Exception as exc:
            _logger.error("熔断审计事件写入失败: %s", exc)

    def record_error(self, reason: str, *, operator: str = "system") -> FuseStatus:
        """累加连续异常；达到阈值立即熔断并原子持久化。"""
        with self._lock:
            if not self._tripped:
                self._consecutive_errors += 1
                if self._consecutive_errors >= self._max_errors:
                    self.trip(
                        f"连续 {self._consecutive_errors} 次异常触发熔断: {reason}",
                        operator=operator,
                    )
                else:
                    self._save_state()
            return self.status()

    def record_success(self) -> FuseStatus:
        """成功写入中断连续错误计数（已熔断时不得自动清零）。"""
        with self._lock:
            if not self._tripped and self._consecutive_errors > 0:
                self._consecutive_errors = 0
                self._save_state()
            return self.status()

    def trip(self, reason: str, *, operator: str = "system") -> FuseStatus:
        """立即触发全局熔断并持久化。"""
        with self._lock:
            self._tripped = True
            self._trip_reason = reason
            self._trip_time = datetime.now(UTC).isoformat()
            self._save_state()
            self._emit_audit("fuse_tripped", reason, operator=operator, success=False)
            return self.status()

    def reset(
        self,
        *,
        confirmation_token: str,
        operator: str,
        device_id: str,
        confirmation_service: ConfirmationService,
    ) -> str:
        """必须消费一次性人工确认令牌后方可复位熔断器。"""
        if not confirmation_token:
            raise ConfirmationError("重置熔断器必须提供一次性人工确认令牌")
        confirmation_service.consume(
            confirmation_token,
            operator=operator,
            target="safety.fuse_reset",
            value="reset",
            device_id=device_id,
        )
        with self._lock:
            old_reason = self._trip_reason
            self._tripped = False
            self._consecutive_errors = 0
            self._trip_reason = ""
            self._trip_time = None
            self._save_state()
            self._emit_audit(
                "fuse_reset",
                f"复位前原因: {old_reason}",
                operator=operator,
                success=True,
            )
            return f"熔断器已复位（此前原因: {old_reason or '无'}）"
