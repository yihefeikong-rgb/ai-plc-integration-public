"""互锁规则加载器与急停恢复锁存契约（整合 interlock-rules.yml 与 robot-mcp 急停契约）。"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

from plc_runtime_mcp.config import SafetyBitAddressConfig, parse_safety_bit_addresses

_logger = logging.getLogger(__name__)

_ALLOWED_S7_TYPES: frozenset[str] = frozenset({"bool", "uint8", "int16", "float32"})


class InterlockConfigError(RuntimeError):
    """互锁规则/写入地址映射配置未成功加载（fail-closed 状态）。"""


@dataclass(frozen=True)
class S7AddressMapping:
    address: str
    target: str
    value_type: str


@dataclass(frozen=True)
class InterlockRule:
    target: str
    require_bits: tuple[str, ...] = ()
    min_value: float | None = None
    max_value: float | None = None
    cooldown_seconds: float | None = None
    shadow_test: bool = False
    description: str = ""

    @property
    def has_numeric_constraints(self) -> bool:
        return (
            self.min_value is not None
            or self.max_value is not None
            or self.cooldown_seconds is not None
        )


def normalize_s7_address(address: str) -> str:
    normalized = "".join(address.upper().split())
    if not normalized:
        raise ValueError("S7 地址不能为空")
    return normalized


def bit_is_set(value: Any) -> bool:
    """严格判定安全位是否置位；None/0/'false'/未知类型一律按 False（fail-closed）。"""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "ok"}
    if isinstance(value, (int, float)):
        return value != 0
    return False


class InterlockRuleStore:
    """加载并校验 interlock-rules.yml，缺失或格式异常时保持 loaded=False（fail-closed）。"""

    def __init__(
        self,
        rules_path: Path | str,
        *,
        safety_bit_overrides: str | dict[str, SafetyBitAddressConfig] | None = None,
    ) -> None:
        self.path = Path(rules_path)
        self._safety_bit_overrides = safety_bit_overrides
        self.loaded: bool = False
        self.load_error: str = ""
        self._rules: list[InterlockRule] = []
        self._rules_by_target: dict[str, list[InterlockRule]] = {}
        self._s7_addresses: dict[str, S7AddressMapping] = {}
        self._safety_bit_addresses: dict[str, SafetyBitAddressConfig] = {}
        self.reload()

    def reload(self) -> None:
        self.loaded = False
        self.load_error = ""
        self._rules = []
        self._rules_by_target = {}
        self._s7_addresses = {}
        self._safety_bit_addresses = {}

        if not self.path.exists():
            self.load_error = f"互锁规则文件不存在: {self.path}"
            _logger.error("互锁规则文件不存在（fail-closed 拒绝写入）: %s", self.path)
            return

        try:
            raw_obj: Any = yaml.safe_load(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw_obj, dict):
                raise ValueError("互锁规则顶层必须是 YAML 映射")
            raw_data = cast(dict[str, Any], raw_obj)

            raw_rules_obj: Any = raw_data.get("write_rules")
            if not isinstance(raw_rules_obj, list) or not raw_rules_obj:
                raise ValueError("write_rules 必须是非空列表")
            raw_rules = cast(list[Any], raw_rules_obj)

            parsed_rules: list[InterlockRule] = []
            by_target: dict[str, list[InterlockRule]] = {}
            for item_obj in raw_rules:
                if not isinstance(item_obj, dict):
                    raise ValueError(f"互锁规则条目格式无效: {item_obj!r}")
                item = cast(dict[str, Any], item_obj)
                target: Any = item.get("target")
                if not isinstance(target, str) or not target.strip():
                    raise ValueError(f"互锁规则缺少有效 target: {item!r}")

                numeric_vals: dict[str, float | None] = {}
                for field_name in ("min_value", "max_value", "cooldown_seconds"):
                    raw_num: Any = item.get(field_name)
                    if raw_num is None:
                        numeric_vals[field_name] = None
                    elif isinstance(raw_num, bool) or not isinstance(
                        raw_num, (int, float)
                    ):
                        raise ValueError(
                            f"互锁规则字段 {field_name} 必须为数值: {target!r} -> {raw_num!r}"
                        )
                    else:
                        numeric_vals[field_name] = float(raw_num)

                raw_bits_obj: Any = item.get("require_bits")
                require_bits: list[str] = []
                if raw_bits_obj is not None:
                    if not isinstance(raw_bits_obj, list):
                        raise ValueError(
                            f"互锁规则 require_bits 必须是字符串列表: {target!r}"
                        )
                    for b in cast(list[Any], raw_bits_obj):
                        if not isinstance(b, str) or not b.strip():
                            raise ValueError(
                                f"互锁规则 require_bits 必须是字符串列表: {target!r}"
                            )
                        require_bits.append(b.strip())

                rule = InterlockRule(
                    target=target.strip(),
                    require_bits=tuple(require_bits),
                    min_value=numeric_vals["min_value"],
                    max_value=numeric_vals["max_value"],
                    cooldown_seconds=numeric_vals["cooldown_seconds"],
                    shadow_test=bool(item.get("shadow_test", False)),
                    description=str(item.get("description", "")),
                )
                parsed_rules.append(rule)
                by_target.setdefault(rule.target.upper(), []).append(rule)

            raw_addrs_obj: Any = raw_data.get("s7_write_addresses", {})
            if not isinstance(raw_addrs_obj, dict):
                raise ValueError("s7_write_addresses 必须是映射")
            raw_addrs = cast(dict[Any, Any], raw_addrs_obj)

            parsed_addrs: dict[str, S7AddressMapping] = {}
            for raw_addr, mapping_obj in raw_addrs.items():
                if not isinstance(raw_addr, str) or not isinstance(mapping_obj, dict):
                    raise ValueError(f"S7 地址映射格式无效: {raw_addr!r}")
                mapping = cast(dict[str, Any], mapping_obj)
                target_name: Any = mapping.get("target")
                val_type: Any = mapping.get("type")
                if not isinstance(target_name, str) or not target_name.strip():
                    raise ValueError(f"S7 地址映射缺少 target: {raw_addr!r}")
                if not isinstance(val_type, str) or val_type not in _ALLOWED_S7_TYPES:
                    raise ValueError(f"S7 地址映射类型无效: {raw_addr!r} -> {val_type!r}")
                norm = normalize_s7_address(raw_addr)
                parsed_addrs[norm] = S7AddressMapping(
                    address=norm, target=target_name.strip(), value_type=val_type
                )

            parsed_safety_bits = parse_safety_bit_addresses(
                raw_data.get("safety_bit_addresses")
            )
            if isinstance(self._safety_bit_overrides, str):
                if self._safety_bit_overrides.strip():
                    parsed_safety_bits.update(
                        parse_safety_bit_addresses(self._safety_bit_overrides)
                    )
            elif self._safety_bit_overrides is not None:
                parsed_safety_bits.update(self._safety_bit_overrides)

            self._rules = parsed_rules
            self._rules_by_target = by_target
            self._s7_addresses = parsed_addrs
            self._safety_bit_addresses = parsed_safety_bits
            self.loaded = True
        except Exception as exc:
            self._rules = []
            self._rules_by_target = {}
            self._s7_addresses = {}
            self._safety_bit_addresses = {}
            self.loaded = False
            self.load_error = str(exc)
            _logger.error("加载互锁规则失败（fail-closed）: %s", exc)

    def rules_for(self, tag_name: str) -> tuple[InterlockRule, ...]:
        return tuple(self._rules_by_target.get(tag_name.upper(), ()))

    def required_bits_for(self, tag_name: str) -> tuple[str, ...]:
        bits: list[str] = []
        for rule in self.rules_for(tag_name):
            for bit in rule.require_bits:
                if bit not in bits:
                    bits.append(bit)
        return tuple(bits)

    def resolve_s7_write_address(self, address: str) -> S7AddressMapping | None:
        if not self.loaded:
            raise InterlockConfigError(
                f"互锁规则配置加载失败，无法解析写入地址: {self.load_error}"
            )
        try:
            norm = normalize_s7_address(address)
        except ValueError:
            return None
        return self._s7_addresses.get(norm)

    def resolve_safety_bit(
        self, symbol: str, *, protocol: str | None = None
    ) -> str:
        entry = self._safety_bit_addresses.get(symbol.strip().upper())
        if entry is None:
            return symbol
        resolved = entry.resolve(protocol)
        return resolved if resolved is not None else symbol

    @property
    def rules(self) -> tuple[InterlockRule, ...]:
        return tuple(self._rules)

    @property
    def s7_write_addresses(self) -> dict[str, S7AddressMapping]:
        return dict(self._s7_addresses)

    @property
    def safety_bit_addresses(self) -> dict[str, SafetyBitAddressConfig]:
        return dict(self._safety_bit_addresses)


class EstopLatch:
    """急停安全回路锁存器（源自 robot-mcp test_estop_contract.py）。

    一旦检测到急停位断开（False）或安全位读取失败（None），锁存器立即进入
    latched=True 状态；即使现场急停按钮恢复为 True，所有写入仍被阻断，
    直到人工显式调用 confirm_recovery() 重新确认安全回路恢复。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._latched: bool = False
        self._latch_reason: str = ""

    @property
    def is_latched(self) -> bool:
        with self._lock:
            return self._latched

    @property
    def latch_reason(self) -> str:
        with self._lock:
            return self._latch_reason

    def evaluate_safety_bit(self, bit_name: str, bit_value: Any) -> tuple[bool, str]:
        """评估安全位状态并更新锁存器。"""
        with self._lock:
            if bit_value is None:
                self._latched = True
                self._latch_reason = f"安全回路状态未知（无法读取 {bit_name}）"
                return False, f"安全回路不可确认: {bit_name} 读取失败（fail-closed）"
            if not bit_is_set(bit_value):
                self._latched = True
                self._latch_reason = f"安全回路触发（{bit_name}=FALSE）"
                return False, f"安全回路未就绪: {bit_name}=FALSE（急停/安全互锁触发）"
            if self._latched:
                return (
                    False,
                    f"安全回路曾触发（{self._latch_reason}），恢复后必须人工重新确认",
                )
            return True, "OK"

    def confirm_recovery(self, *, safety_ok: bool) -> tuple[bool, str]:
        """人工确认急停恢复；仅当当前安全回路明确就绪时才解除锁存。"""
        with self._lock:
            if not safety_ok:
                return False, "安全回路仍未就绪，拒绝解除急停锁存"
            self._latched = False
            self._latch_reason = ""
            return True, "急停安全回路恢复已重新确认"
