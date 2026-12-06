"""统一确定性安全护栏（SafetyGate）— 串联全部 6 条安全不变量。"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from plc_runtime_mcp.config import (
    ControlTarget,
    RuntimeSettings,
    TargetConfigurationError,
    require_control_ip,
    require_opcua_endpoint,
    validate_control_target,
)
from plc_runtime_mcp.safety.confirmation import ConfirmationError, ConfirmationService
from plc_runtime_mcp.safety.fuse import FuseStatus, PersistentFuse
from plc_runtime_mcp.safety.hmac_audit import (
    AuditConfigurationError,
    AuditLogger,
    AuditStorageError,
)
from plc_runtime_mcp.safety.interlock import EstopLatch, InterlockConfigError
from plc_runtime_mcp.safety.risk_levels import RiskLevel, is_default_disabled
from plc_runtime_mcp.safety.shadow_sim import PreWriteChecker, ShadowResult
from plc_runtime_mcp.safety.validator import (
    AsyncBitReader,
    BitReader,
    ValidationResult,
    WriteValidator,
)


@dataclass(frozen=True)
class SafetyResult:
    """安全门禁评估与执行结果。"""

    allowed: bool
    reason: str
    needs_confirmation: bool = False
    audit_id: str = ""
    readback_value: Any = None
    validation_result: ValidationResult | None = None
    shadow_result: ShadowResult | None = None
    warnings: list[str] = field(default_factory=list[str])

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "needs_confirmation": self.needs_confirmation,
            "audit_id": self.audit_id,
            "readback_value": self.readback_value,
            "warnings": list(self.warnings),
        }


class SafetyGate:
    """统一安全拦截与受控写入管线。

    写入链路严格顺序（任一环失败立即 fail-closed 阻断下发）：
      1. 风险等级检查（L4 真实设备硬禁用）
      2. 目标身份强绑定（防 IP / OPC UA 端点 / profile 漂移）
      3. 禁止模式 + 熔断器 + 急停锁存 + 互锁规则（require_bits / min / max / cooldown / 跳变）
      4. 影子预检查（静态范围 + 变化率 + 基线防污染）
      5. 一次性人工确认令牌消费（当 needs_confirmation=True）
      6. 先审计后执行（HMAC 哈希链记录 control_intent，审计失败立即阻断写入）
      7. 执行真实写入并执行事后只读回验 + 更新熔断计数与结果审计
    """

    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        audit_logger: AuditLogger | None = None,
        fuse: PersistentFuse | None = None,
        confirmation_service: ConfirmationService | None = None,
        bit_reader: BitReader | None = None,
        async_bit_reader: AsyncBitReader | None = None,
    ) -> None:
        self._settings = settings or RuntimeSettings()
        self._audit = audit_logger or AuditLogger(
            self._settings.resolved_audit_log_path(),
            hmac_key=self._settings.audit_hmac_key or None,
        )
        self._fuse = fuse or PersistentFuse(
            self._settings.resolved_fuse_state_path(),
            max_errors=self._settings.safety_max_consecutive_errors,
            audit_logger=self._audit,
        )
        self._confirmation = confirmation_service or ConfirmationService(
            secret=self._settings.confirmation_secret or None,
            store_path=self._settings.confirmation_store_path or None,
        )
        self._estop_latch = EstopLatch()
        self._validator = WriteValidator(
            rules_path=self._settings.resolved_interlock_rules_path(),
            fuse=self._fuse,
            write_confirm=self._settings.write_confirm_enabled,
            bit_reader=bit_reader,
            async_bit_reader=async_bit_reader,
            estop_latch=self._estop_latch,
            safety_bit_overrides=self._settings.safety_bit_addresses or None,
        )
        self._shadow = PreWriteChecker()

    @property
    def audit(self) -> AuditLogger:
        return self._audit

    @property
    def fuse(self) -> PersistentFuse:
        return self._fuse

    @property
    def validator(self) -> WriteValidator:
        return self._validator

    @property
    def shadow(self) -> PreWriteChecker:
        return self._shadow

    @property
    def confirmation(self) -> ConfirmationService:
        return self._confirmation

    @property
    def estop_latch(self) -> EstopLatch:
        return self._estop_latch

    def set_bit_reader(self, reader_fn: BitReader | None) -> None:
        self._validator.set_bit_reader(reader_fn)

    def set_async_bit_reader(self, reader_fn: AsyncBitReader | None) -> None:
        self._validator.set_async_bit_reader(reader_fn)

    def check_target_binding(
        self,
        *,
        protocol: str,
        target_ip: str | None = None,
        opcua_endpoint: str | None = None,
    ) -> ControlTarget:
        """核验控制目标与受控隔离配置严格一致，拒绝漂移。"""
        target = validate_control_target(self._settings)
        proto = protocol.lower().strip()
        if proto in {"s7", "plcsim"} and target_ip is not None:
            require_control_ip(target_ip, target=target)
        elif proto == "opcua" and opcua_endpoint is not None:
            require_opcua_endpoint(opcua_endpoint, target=target)
        return target

    async def execute_safe_write(
        self,
        *,
        protocol: str,
        tag_name: str,
        value: Any,
        device_id: str,
        write_fn: Callable[[], Awaitable[Any]],
        readback_fn: Callable[[], Awaitable[Any]] | None = None,
        current_value: Any = None,
        operator: str = "ai-agent",
        confirmation_token: str = "",
        target_ip: str | None = None,
        opcua_endpoint: str | None = None,
        risk_level: RiskLevel = RiskLevel.L3_SIM_CONTROL,
    ) -> SafetyResult:
        """执行完整安全门禁保护的受控写入。"""
        # 1. 风险等级检查（L4 默认硬禁用）
        if is_default_disabled(risk_level):
            return SafetyResult(
                allowed=False,
                reason=f"风险等级 {risk_level.value}（真实产线设备）默认硬禁用，拒绝写入",
            )

        # 2. 目标身份强绑定（防目标漂移）
        try:
            self.check_target_binding(
                protocol=protocol, target_ip=target_ip, opcua_endpoint=opcua_endpoint
            )
        except TargetConfigurationError as exc:
            return SafetyResult(allowed=False, reason=f"目标漂移被拒绝: {exc}")

        # 3. 互锁规则 / 禁止标签 / 熔断器 / 急停锁存 / 限幅 / 冷却 / 跳变
        try:
            v_result = await self._validator.validate_async(
                tag_name,
                value,
                current_value,
                operator=operator,
                protocol=protocol,
            )
        except InterlockConfigError as exc:
            return SafetyResult(allowed=False, reason=str(exc))

        if not v_result.allowed:
            self._log_rejected(tag_name, value, operator, v_result.reason)
            return SafetyResult(
                allowed=False,
                reason=v_result.reason,
                needs_confirmation=v_result.needs_confirmation,
                validation_result=v_result,
            )

        # 4. 影子预检查
        s_result = await self._shadow.simulate_write(tag_name, value, current_value)
        if not s_result.safe:
            self._fuse.record_error(s_result.reason, operator=operator)
            self._log_rejected(tag_name, value, operator, s_result.reason)
            return SafetyResult(
                allowed=False,
                reason=s_result.reason,
                validation_result=v_result,
                shadow_result=s_result,
                warnings=list(s_result.warnings),
            )

        # 5. 双人确认令牌检查（需确认时必须一次性消费绑定令牌）
        if v_result.needs_confirmation:
            if not confirmation_token:
                reason = f"写入 {tag_name} 需要人工确认（缺少一次性确认令牌）"
                self._log_rejected(tag_name, value, operator, reason)
                return SafetyResult(
                    allowed=False,
                    reason=reason,
                    needs_confirmation=True,
                    validation_result=v_result,
                    shadow_result=s_result,
                )
            try:
                self._confirmation.consume(
                    confirmation_token,
                    operator=operator,
                    target=tag_name,
                    value=value,
                    device_id=device_id,
                )
            except ConfirmationError as exc:
                reason = f"人工确认令牌校验失败: {exc}"
                self._log_rejected(tag_name, value, operator, reason)
                return SafetyResult(
                    allowed=False,
                    reason=reason,
                    needs_confirmation=True,
                    validation_result=v_result,
                    shadow_result=s_result,
                )

        # 6. 先审计后执行（fail-closed：审计存储不可写或生产缺密钥直接阻断下发）
        try:
            intent_entry = self._audit.begin_control_operation(
                operation=f"{protocol}.write",
                target=tag_name,
                actor=operator,
                params={"value": value, "device_id": device_id},
            )
        except (AuditConfigurationError, AuditStorageError) as exc:
            return SafetyResult(
                allowed=False,
                reason=f"先审计后执行失败（fail-closed 阻断写入）: {exc}",
                validation_result=v_result,
                shadow_result=s_result,
            )

        audit_id = str(intent_entry.get("hash", ""))

        # 7. 执行实际写入 + 事后只读回验
        try:
            await write_fn()
        except Exception as exc:
            self._fuse.record_error(f"写入执行异常: {exc}", operator=operator)
            self._log_rejected(tag_name, value, operator, f"写入失败: {exc}")
            return SafetyResult(
                allowed=False,
                reason=f"写入执行失败: {exc}",
                audit_id=audit_id,
                validation_result=v_result,
                shadow_result=s_result,
            )

        readback: Any = None
        if readback_fn is not None:
            try:
                readback = await readback_fn()
            except Exception as exc:
                self._fuse.record_error(f"事后回读失败: {exc}", operator=operator)
                return SafetyResult(
                    allowed=False,
                    reason=f"写入已发送但事后只读回验失败: {exc}",
                    audit_id=audit_id,
                    validation_result=v_result,
                    shadow_result=s_result,
                )

        self._fuse.record_success()
        self._audit.log(
            "write_committed",
            tag_name,
            str(value),
            operator=operator,
            success=True,
            detail=f"readback={readback!r}",
        )
        return SafetyResult(
            allowed=True,
            reason="安全写入并回读核验完成",
            needs_confirmation=v_result.needs_confirmation,
            audit_id=audit_id,
            readback_value=readback,
            validation_result=v_result,
            shadow_result=s_result,
            warnings=list(s_result.warnings),
        )

    def _log_rejected(
        self, tag_name: str, value: Any, operator: str, reason: str
    ) -> None:
        with contextlib.suppress(Exception):
            self._audit.log(
                "write_rejected",
                tag_name,
                str(value),
                operator=operator,
                success=False,
                detail=reason,
            )

    def reset_fuse(
        self, *, confirmation_token: str, operator: str, device_id: str
    ) -> str:
        return self._fuse.reset(
            confirmation_token=confirmation_token,
            operator=operator,
            device_id=device_id,
            confirmation_service=self._confirmation,
        )

    def safety_status(self) -> dict[str, Any]:
        fuse_state: FuseStatus = self._fuse.status()
        audit_ok: bool
        audit_error = ""
        try:
            audit_ok = self._audit.verify()
        except AuditStorageError as exc:
            audit_ok = False
            audit_error = str(exc)

        recent = []
        try:
            recent = self._audit.read_logs(limit=10)
        except OSError:
            recent = []

        return {
            "rules_loaded": self._validator.rules_loaded,
            "fuse": fuse_state.to_dict(),
            "estop_latched": self._estop_latch.is_latched,
            "estop_latch_reason": self._estop_latch.latch_reason,
            "audit_chain_valid": audit_ok,
            "audit_error": audit_error,
            "audit_ephemeral_key": self._audit.ephemeral_key,
            "recent_audit_count": len(recent),
        }
