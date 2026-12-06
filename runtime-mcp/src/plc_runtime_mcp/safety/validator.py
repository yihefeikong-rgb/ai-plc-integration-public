"""写入安全校验器 — 强类型融合互锁规则、急停锁存、限幅、冷却、跳变检测与熔断器。"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plc_runtime_mcp.config import SafetyBitAddressConfig
from plc_runtime_mcp.safety.fuse import PersistentFuse
from plc_runtime_mcp.safety.interlock import (
    EstopLatch,
    InterlockRuleStore,
    S7AddressMapping,
)
from plc_runtime_mcp.safety.shadow_sim import FORBIDDEN_PATTERNS, is_forbidden_tag_name

_logger = logging.getLogger(__name__)

BitReader = Callable[[str], bool | None]
AsyncBitReader = Callable[[str], Awaitable[bool | None]]

CONFIRM_PATTERNS: tuple[str, ...] = (
    r".*MOTOR.*",
    r".*PUMP.*",
    r".*VALVE.*",
    r".*ROBOT.*",
    r".*CONVEYOR.*",
    r".*HEATER.*",
    r".*PRESS.*",
)


@dataclass(frozen=True)
class ValidationResult:
    allowed: bool
    reason: str
    needs_confirmation: bool = False


class WriteValidator:
    """确定性写入安全校验器（严格满足 6 条安全不变量）。"""

    def __init__(
        self,
        *,
        rules_path: Path | str,
        fuse: PersistentFuse,
        write_confirm: bool = True,
        bit_reader: BitReader | None = None,
        async_bit_reader: AsyncBitReader | None = None,
        estop_latch: EstopLatch | None = None,
        safety_bit_overrides: str | dict[str, SafetyBitAddressConfig] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._store = InterlockRuleStore(
            rules_path, safety_bit_overrides=safety_bit_overrides
        )
        self._fuse = fuse
        self._write_confirm = write_confirm
        self._bit_reader: BitReader | None = bit_reader
        self._async_bit_reader: AsyncBitReader | None = async_bit_reader
        self._estop_latch = estop_latch or EstopLatch()
        self._last_write_time: dict[str, float] = {}

    @property
    def rules_loaded(self) -> bool:
        return self._store.loaded

    @property
    def fuse(self) -> PersistentFuse:
        return self._fuse

    @property
    def estop_latch(self) -> EstopLatch:
        return self._estop_latch

    @property
    def store(self) -> InterlockRuleStore:
        return self._store

    def set_bit_reader(self, reader_fn: BitReader | None) -> None:
        self._bit_reader = reader_fn

    def set_async_bit_reader(self, reader_fn: AsyncBitReader | None) -> None:
        self._async_bit_reader = reader_fn

    def resolve_s7_write_address(self, address: str) -> S7AddressMapping | None:
        return self._store.resolve_s7_write_address(address)

    def resolve_safety_bit_address(
        self, bit_name: str, *, protocol: str | None = None
    ) -> str:
        return self._store.resolve_safety_bit(bit_name, protocol=protocol)

    def _prefetch_required_bits(
        self, tag_name: str, *, protocol: str | None = None
    ) -> dict[str, bool | None]:
        """在锁外执行安全位网络 I/O 读取，避免阻塞并发校验。"""
        if self._bit_reader is None:
            return {}
        states: dict[str, bool | None] = {}
        for bit_symbol in self._store.required_bits_for(tag_name):
            resolved_addr = self.resolve_safety_bit_address(
                bit_symbol, protocol=protocol
            )
            try:
                states[bit_symbol] = self._bit_reader(resolved_addr)
            except Exception as exc:
                _logger.error(
                    "安全位读取异常: %r (mapped=%r): %s",
                    bit_symbol,
                    resolved_addr,
                    exc,
                )
                states[bit_symbol] = None
        return states

    async def _prefetch_required_bits_async(
        self, tag_name: str, *, protocol: str | None = None
    ) -> dict[str, bool | None]:
        """异步在锁外预取安全位状态（支持 async_bit_reader 与同步 bit_reader）。"""
        if self._async_bit_reader is None and self._bit_reader is None:
            return {}
        states: dict[str, bool | None] = {}
        for bit_symbol in self._store.required_bits_for(tag_name):
            resolved_addr = self.resolve_safety_bit_address(
                bit_symbol, protocol=protocol
            )
            try:
                if self._async_bit_reader is not None:
                    states[bit_symbol] = await self._async_bit_reader(resolved_addr)
                elif self._bit_reader is not None:
                    states[bit_symbol] = self._bit_reader(resolved_addr)
            except Exception as exc:
                _logger.error(
                    "异步安全位读取异常: %r (mapped=%r): %s",
                    bit_symbol,
                    resolved_addr,
                    exc,
                )
                states[bit_symbol] = None
        return states

    def validate(
        self,
        tag_name: str,
        value: Any,
        current_value: Any = None,
        *,
        operator: str = "ai-agent",
        protocol: str | None = None,
    ) -> ValidationResult:
        prefetched_bits = self._prefetch_required_bits(tag_name, protocol=protocol)
        with self._lock:
            return self._validate_locked(
                tag_name,
                value,
                current_value,
                prefetched_bits,
                has_bit_reader=self._bit_reader is not None,
                operator=operator,
            )

    async def validate_async(
        self,
        tag_name: str,
        value: Any,
        current_value: Any = None,
        *,
        operator: str = "ai-agent",
        protocol: str | None = None,
    ) -> ValidationResult:
        prefetched_bits = await self._prefetch_required_bits_async(
            tag_name, protocol=protocol
        )
        with self._lock:
            return self._validate_locked(
                tag_name,
                value,
                current_value,
                prefetched_bits,
                has_bit_reader=(
                    self._async_bit_reader is not None or self._bit_reader is not None
                ),
                operator=operator,
            )

    def _validate_locked(
        self,
        tag_name: str,
        value: Any,
        current_value: Any,
        prefetched_bits: dict[str, bool | None],
        *,
        has_bit_reader: bool,
        operator: str,
    ) -> ValidationResult:
        # 0. 互锁规则配置未加载 → fail-closed
        if not self._store.loaded:
            self._fuse.record_error("互锁规则未加载", operator=operator)
            return ValidationResult(False, "互锁规则加载失败，拒绝写入")

        # 1. 禁止写入的安全标签（急停/安全位永远只读）
        if is_forbidden_tag_name(tag_name):
            self._fuse.record_error(f"禁止写入安全标签: {tag_name}", operator=operator)
            return ValidationResult(False, f"禁止写入安全标签: {tag_name}")

        # 2. 熔断器状态检查
        fuse_status = self._fuse.status()
        if fuse_status.tripped:
            return ValidationResult(
                False,
                (
                    f"熔断: {fuse_status.trip_reason}"
                    f"（连续 {fuse_status.consecutive_errors} 次异常，请人工介入重置）"
                ),
            )

        # 数值解析（仅做一次）
        numeric_value: float | None
        if isinstance(value, bool):
            numeric_value = float(int(value))
        else:
            try:
                numeric_value = float(value)
            except (ValueError, TypeError):
                numeric_value = None

        # 3. 互锁规则校验（require_bits / min / max / cooldown）
        rule_failure = self._check_interlock_rules(
            tag_name,
            value,
            numeric_value,
            prefetched_bits,
            has_bit_reader=has_bit_reader,
            operator=operator,
        )
        if rule_failure is not None:
            return rule_failure

        # 4. 全局合理范围检查
        if numeric_value is not None:
            if not math.isfinite(numeric_value):
                self._fuse.record_error(f"非有限数值: {value}", operator=operator)
                return ValidationResult(False, f"值必须是有限数值: {value}")
            if abs(numeric_value) > 1_000_000:
                self._fuse.record_error(f"值超出合理范围: {value}", operator=operator)
                return ValidationResult(False, f"值 {value} 超出合理范围")

        # 5. 值跳变检测（防止字符串化绕过）
        current_numeric: float | None = None
        if current_value is not None and not isinstance(current_value, bool):
            try:
                current_numeric = float(current_value)
            except (ValueError, TypeError):
                current_numeric = None
        if (
            current_numeric is not None
            and numeric_value is not None
            and abs(current_numeric) > 0.001
            and abs(numeric_value - current_numeric) > abs(current_numeric) * 10
        ):
            self._fuse.record_error(
                f"值跳变过大: {current_value} -> {value}", operator=operator
            )
            return ValidationResult(False, f"值跳变过大: {current_value} -> {value}")

        tag_upper = tag_name.upper()
        needs = self._write_confirm and any(
            re.match(pat, tag_upper) is not None for pat in CONFIRM_PATTERNS
        )
        return ValidationResult(True, "OK", needs_confirmation=needs)

    def _check_interlock_rules(
        self,
        tag_name: str,
        value: Any,
        numeric_value: float | None,
        prefetched_bits: dict[str, bool | None],
        *,
        has_bit_reader: bool,
        operator: str,
    ) -> ValidationResult | None:
        tag_key = tag_name.upper()
        rules = self._store.rules_for(tag_name)
        for rule in rules:
            if rule.require_bits:
                if not has_bit_reader:
                    self._fuse.record_error("缺少安全位 bit_reader", operator=operator)
                    return ValidationResult(
                        False,
                        f"安全前置条件无法验证（未注册 bit_reader）: {list(rule.require_bits)}",
                    )
                for bit_addr in rule.require_bits:
                    bit_val = prefetched_bits.get(bit_addr)
                    ok, reason = self._estop_latch.evaluate_safety_bit(bit_addr, bit_val)
                    if not ok:
                        self._fuse.record_error(reason, operator=operator)
                        return ValidationResult(False, reason)

            if numeric_value is None:
                if rule.has_numeric_constraints:
                    self._fuse.record_error(
                        f"互锁规则要求数值: {value!r}", operator=operator
                    )
                    return ValidationResult(
                        False, f"互锁规则要求数值，收到非数值: {value!r}"
                    )
                continue

            if not math.isfinite(numeric_value):
                self._fuse.record_error(f"非有限数值: {value}", operator=operator)
                return ValidationResult(False, f"值必须是有限数值: {value}")

            if rule.max_value is not None and numeric_value > rule.max_value:
                self._fuse.record_error(
                    f"超出最大值限制: {numeric_value} > {rule.max_value}",
                    operator=operator,
                )
                return ValidationResult(
                    False, f"超出最大值限制: {numeric_value} > {rule.max_value}"
                )

            if rule.min_value is not None and numeric_value < rule.min_value:
                self._fuse.record_error(
                    f"低于最小值限制: {numeric_value} < {rule.min_value}",
                    operator=operator,
                )
                return ValidationResult(
                    False, f"低于最小值限制: {numeric_value} < {rule.min_value}"
                )

            if rule.cooldown_seconds:
                last_time = self._last_write_time.get(tag_key, 0.0)
                elapsed = time.time() - last_time
                if elapsed < rule.cooldown_seconds:
                    return ValidationResult(
                        False,
                        f"冷却时间未到: 还需等待 {rule.cooldown_seconds - elapsed:.1f}s",
                    )

        if rules:
            self._last_write_time[tag_key] = time.time()
        return None


__all__ = [
    "AsyncBitReader",
    "BitReader",
    "CONFIRM_PATTERNS",
    "FORBIDDEN_PATTERNS",
    "ValidationResult",
    "WriteValidator",
]
