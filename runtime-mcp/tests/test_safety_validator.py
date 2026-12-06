"""WriteValidator 互锁校验、禁止标签、限幅、冷却、跳变与非法配置 fail-closed 测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from plc_runtime_mcp.config import parse_max_consecutive_errors
from plc_runtime_mcp.safety import (
    AuditLogger,
    InterlockConfigError,
    PersistentFuse,
    WriteValidator,
)


@pytest.mark.parametrize("raw", ["abc", "", "0", "-3", True, False, None])
def test_invalid_max_consecutive_errors_fails_closed_to_one(raw: object) -> None:
    assert parse_max_consecutive_errors(raw) == 1


def test_valid_max_consecutive_errors() -> None:
    assert parse_max_consecutive_errors("3") == 3
    assert parse_max_consecutive_errors(5) == 5


@pytest.mark.parametrize(
    "tag",
    [
        "DB1.ESTOP",
        "DB1.EmergencyStopOff",
        "M0.E_STOP",
        "DB1.SafetyOK",
        "SAFE_DOOR_UNLOCK",
        "S_ESTOP_RESET",
    ],
)
def test_forbidden_safety_tags_always_rejected(
    tmp_path: Path, repo_root: Path, audit_logger: AuditLogger, tag: str
) -> None:
    f = PersistentFuse(tmp_path / "fuse.json", max_errors=10, audit_logger=audit_logger)
    v = WriteValidator(
        rules_path=repo_root / "config" / "interlock-rules.yml",
        fuse=f,
        bit_reader=lambda _: True,
    )
    res = v.validate(tag, True)
    assert res.allowed is False
    assert "禁止写入安全标签" in res.reason


def test_missing_interlock_rules_file_fails_closed(
    tmp_path: Path, fuse: PersistentFuse
) -> None:
    v = WriteValidator(
        rules_path=tmp_path / "nonexistent.yml", fuse=fuse, bit_reader=lambda _: True
    )
    assert v.rules_loaded is False
    res = v.validate("DB1.MotorSpeed", 100)
    assert res.allowed is False
    assert "加载失败" in res.reason
    with pytest.raises(InterlockConfigError):
        v.resolve_s7_write_address("M0.1")


def test_corrupt_numeric_interlock_field_fails_closed(
    tmp_path: Path, fuse: PersistentFuse
) -> None:
    bad_rules = tmp_path / "bad_rules.yml"
    bad_rules.write_text(
        "write_rules:\n  - target: DB1.MotorSpeed\n    max_value: 'not-a-number'\n",
        encoding="utf-8",
    )
    v = WriteValidator(rules_path=bad_rules, fuse=fuse, bit_reader=lambda _: True)
    assert v.rules_loaded is False
    assert v.validate("DB1.MotorSpeed", 100).allowed is False


def test_value_limits_non_numeric_and_cooldown(
    tmp_path: Path, repo_root: Path, audit_logger: AuditLogger
) -> None:
    f = PersistentFuse(tmp_path / "fuse.json", max_errors=10, audit_logger=audit_logger)
    v = WriteValidator(
        rules_path=repo_root / "config" / "interlock-rules.yml",
        fuse=f,
        bit_reader=lambda _: True,
    )
    assert v.validate("DB1.MotorSpeed", 9999).allowed is False
    assert v.validate("DB1.MotorSpeed", -1).allowed is False
    assert v.validate("DB1.MotorSpeed", "fast").allowed is False
    assert v.validate("DB1.MotorSpeed", float("nan")).allowed is False
    assert v.validate("DB1.MotorSpeed", 1500).allowed is True
    assert v.validate("DB1.MotorSpeed", 1500).needs_confirmation is True

    # HeaterPower 有 5s 冷却
    first = v.validate("DB1.HeaterPower", 50)
    assert first.allowed is True
    second = v.validate("DB1.HeaterPower", 55)
    assert second.allowed is False
    assert "冷却时间" in second.reason


def test_large_value_jump_and_global_bounds_rejected(
    tmp_path: Path, repo_root: Path, audit_logger: AuditLogger
) -> None:
    f = PersistentFuse(tmp_path / "fuse.json", max_errors=10, audit_logger=audit_logger)
    v = WriteValidator(
        rules_path=repo_root / "config" / "interlock-rules.yml",
        fuse=f,
        bit_reader=lambda _: True,
    )
    jump = v.validate("DB2.Setpoint", 500, current_value=10)
    assert jump.allowed is False
    assert "跳变过大" in jump.reason

    too_big = v.validate("DB2.Setpoint", "1e9")
    assert too_big.allowed is False
    assert "超出合理范围" in too_big.reason
