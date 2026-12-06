"""互锁安全位 fail-closed 与急停恢复重新确认锁存契约测试。"""

from __future__ import annotations

from pathlib import Path

from plc_runtime_mcp.safety import (
    AuditLogger,
    EstopLatch,
    PersistentFuse,
    WriteValidator,
)


def test_missing_bit_reader_fails_closed(
    tmp_path: Path, repo_root: Path, audit_logger: AuditLogger
) -> None:
    f = PersistentFuse(tmp_path / "fuse.json", max_errors=5, audit_logger=audit_logger)
    v = WriteValidator(
        rules_path=repo_root / "config" / "interlock-rules.yml",
        fuse=f,
        bit_reader=None,
    )
    res = v.validate("DB1.MotorSpeed", 1000)
    assert res.allowed is False
    assert "bit_reader" in res.reason


def test_estop_latch_blocks_until_explicit_recovery_confirmation(
    tmp_path: Path, repo_root: Path, audit_logger: AuditLogger
) -> None:
    """吸收 robot-mcp test_estop_contract.py：急停触发或未知后必须显式重新确认。"""
    bits: dict[str, bool | None] = {
        "DB1.SafetyOK": True,
        "DB1.EmergencyStopOff": True,
    }
    latch = EstopLatch()
    f = PersistentFuse(tmp_path / "fuse.json", max_errors=10, audit_logger=audit_logger)
    v = WriteValidator(
        rules_path=repo_root / "config" / "interlock-rules.yml",
        fuse=f,
        bit_reader=lambda addr: bits.get(addr),
        estop_latch=latch,
    )

    assert v.validate("DB1.MOTOR_RUN", True).allowed is True

    # 1. 急停触发 → 拒绝并锁存
    bits["DB1.EmergencyStopOff"] = False
    blocked = v.validate("DB1.MOTOR_RUN", True)
    assert blocked.allowed is False
    assert "安全回路" in blocked.reason
    assert latch.is_latched is True

    # 2. 即使急停按钮弹起（True），未经重新确认仍拒绝写入
    bits["DB1.EmergencyStopOff"] = True
    still_blocked = v.validate("DB1.MOTOR_RUN", True)
    assert still_blocked.allowed is False
    assert "重新确认" in still_blocked.reason

    # 3. 安全回路未就绪时拒绝解除锁存
    ok_bad, _ = latch.confirm_recovery(safety_ok=False)
    assert ok_bad is False
    assert latch.is_latched is True

    # 4. 明确重新确认恢复后允许写入
    ok_good, _ = latch.confirm_recovery(safety_ok=True)
    assert ok_good is True
    assert v.validate("DB1.MOTOR_RUN", True).allowed is True

    # 5. 安全位读取返回 None（通信异常）→ fail-closed 且再次锁存
    bits["DB1.SafetyOK"] = None
    unknown = v.validate("DB1.MOTOR_RUN", True)
    assert unknown.allowed is False
    assert "安全回路" in unknown.reason
    assert latch.is_latched is True
