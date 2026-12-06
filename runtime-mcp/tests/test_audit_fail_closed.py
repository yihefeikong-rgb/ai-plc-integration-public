"""HMAC-SHA256 链式审计 fail-closed、脱敏、防篡改与先审计后执行测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from plc_runtime_mcp.config import RuntimeSettings
from plc_runtime_mcp.safety import (
    AuditConfigurationError,
    AuditLogger,
    AuditStorageError,
    SafetyGate,
)


def test_production_rejects_missing_hmac_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AUDIT_HMAC_KEY", raising=False)
    with pytest.raises(AuditConfigurationError, match="AUDIT_HMAC_KEY"):
        AuditLogger(tmp_path / "audit.log", production=True)


def test_production_rejects_unauthenticated_actor(tmp_path: Path) -> None:
    logger = AuditLogger(tmp_path / "audit.log", hmac_key="prod-key", production=True)
    with pytest.raises(AuditConfigurationError, match="已认证操作者"):
        logger.ensure_control_ready("")
    with pytest.raises(AuditConfigurationError, match="已认证操作者"):
        logger.ensure_control_ready("ai-agent")


def test_audit_redacts_secrets_before_persisting(tmp_path: Path) -> None:
    log_path = tmp_path / "audit.log"
    logger = AuditLogger(log_path, hmac_key="test-key")
    logger.log_operation(
        "control_intent",
        actor="local:abc",
        params={"api_key": "secret-val-1", "nested": {"token": "secret-val-2"}},
        detail="authorization=Bearer-secret-val-3",
        safe="kept",
    )
    raw = log_path.read_text(encoding="utf-8")
    assert "secret-val-1" not in raw
    assert "secret-val-2" not in raw
    assert "secret-val-3" not in raw
    entry = json.loads(raw)
    assert entry["safe"] == "kept"
    assert logger.verify() is True


def test_tampering_and_blank_truncation_detected_and_fail_closed(
    tmp_path: Path,
) -> None:
    log_path = tmp_path / "audit.log"
    logger = AuditLogger(log_path, hmac_key="chain-key")
    logger.log("write", "DB1.MotorSpeed", "100", operator="op1")
    logger.log("write", "DB1.MotorSpeed", "200", operator="op1")
    assert logger.verify() is True

    # 篡改第二条记录的 value
    lines = log_path.read_text(encoding="utf-8").splitlines()
    second = json.loads(lines[1])
    second["value"] = "9999"
    lines[1] = json.dumps(second, ensure_ascii=False)
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert logger.verify() is False

    # 空白截断篡改不得静默重锚
    log_path.write_text("\n\n   \n", encoding="utf-8")
    assert logger.verify() is False
    with pytest.raises(AuditStorageError):
        logger.log("write", "DB1.MotorSpeed", "300", operator="op1")


@pytest.mark.asyncio
async def test_safety_gate_blocks_write_before_driver_when_audit_unavailable(
    writable_settings: RuntimeSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """先审计后执行：审计存储不可用时绝不能触发底层 write_fn。"""
    gate = SafetyGate(settings=writable_settings, bit_reader=lambda _: True)
    called = False

    def broken_audit(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise AuditStorageError("disk read-only")

    monkeypatch.setattr(gate.audit, "begin_control_operation", broken_audit)

    async def _write() -> None:
        nonlocal called
        called = True

    res = await gate.execute_safe_write(
        protocol="s7",
        tag_name="DB2.Setpoint",
        value=10,
        device_id="s7:192.168.0.1:0:1",
        write_fn=_write,
        target_ip="192.168.0.1",
    )
    assert res.allowed is False
    assert "先审计后执行" in res.reason
    assert called is False
