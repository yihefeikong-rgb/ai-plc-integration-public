"""写入前置检查器（PreWriteChecker / ShadowSimulator）— 静态安全与变化率检测。"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

FORBIDDEN_PATTERNS: tuple[str, ...] = (
    r".*ESTOP.*",
    r".*EMERGENCY.*",
    r".*E_STOP.*",
    r".*SAFETY.*",
    r".*SAFE_.*",
    r".*S_ESTOP.*",
)


@dataclass
class ShadowResult:
    safe: bool
    reason: str = ""
    predicted_value: Any = None
    warnings: list[str] = field(default_factory=list[str])


def is_forbidden_tag_name(tag_name: str) -> bool:
    """判断标签名是否命中禁止写入的安全模式（急停/安全位永远只读）。"""
    upper = tag_name.upper()
    return any(re.match(pat, upper) is not None for pat in FORBIDDEN_PATTERNS)


class PreWriteChecker:
    """写入前置检查器（静态范围 + 禁止标签 + 变化率基线保护）。

    被拒（超界/跳变/NaN）的写入值绝不污染历史基线。
    """

    def __init__(
        self,
        *,
        max_history: int = 5,
        max_history_tags: int = 256,
        max_abs_value: float = 1_000_000.0,
        max_change_ratio: float = 10.0,
    ) -> None:
        self._history: dict[str, list[float]] = {}
        self._max_history = max_history
        self._max_history_tags = max_history_tags
        self._max_abs_value = max_abs_value
        self._max_change_ratio = max_change_ratio

    def _check_value_bounds(self, value: Any) -> list[str]:
        warnings: list[str] = []
        if isinstance(value, bool):
            return warnings
        try:
            numeric = float(value)
        except (ValueError, TypeError):
            return warnings
        if math.isnan(numeric):
            warnings.append("值为 NaN")
        elif not math.isfinite(numeric):
            warnings.append(f"值 {value} 不是有限数值")
        elif abs(numeric) > self._max_abs_value:
            warnings.append(f"值 {value} 超出合理范围（超过 {int(self._max_abs_value):,}）")
        return warnings

    def _check_change_rate(
        self, tag: str, value: Any, *, record_history: bool = True
    ) -> list[str]:
        warnings: list[str] = []
        if isinstance(value, bool):
            return warnings
        try:
            numeric = float(value)
        except (ValueError, TypeError):
            return warnings
        if not math.isfinite(numeric):
            return warnings

        history = self._history.get(tag)
        if history:
            prev = history[-1]
            if abs(prev) > 0.001:
                ratio = abs(numeric - prev) / abs(prev)
                if ratio > self._max_change_ratio:
                    warnings.append(
                        f"值跳变过大: {prev} -> {value} (变化率 {ratio:.1f}x)"
                    )

        if record_history and not warnings:
            if tag not in self._history:
                if len(self._history) >= self._max_history_tags:
                    self._history.pop(next(iter(self._history)))
                self._history[tag] = []
            else:
                self._history[tag] = self._history.pop(tag)
            bucket = self._history[tag]
            bucket.append(numeric)
            if len(bucket) > self._max_history:
                del bucket[: len(bucket) - self._max_history]

        return warnings

    def check_sync(
        self, tag: str, value: Any, current_value: Any = None
    ) -> ShadowResult:
        if is_forbidden_tag_name(tag):
            return ShadowResult(
                safe=False,
                reason=f"禁止写入安全标签: {tag}",
                predicted_value=current_value,
            )

        warnings: list[str] = []
        warnings.extend(self._check_value_bounds(value))
        warnings.extend(
            self._check_change_rate(tag, value, record_history=not warnings)
        )
        if warnings:
            return ShadowResult(
                safe=False,
                reason="; ".join(warnings),
                predicted_value=current_value,
                warnings=warnings,
            )
        return ShadowResult(safe=True, reason="仿真通过", predicted_value=value)

    async def simulate_write(
        self, tag: str, value: Any, current_value: Any = None
    ) -> ShadowResult:
        return self.check_sync(tag, value, current_value)


ShadowSimulator = PreWriteChecker
