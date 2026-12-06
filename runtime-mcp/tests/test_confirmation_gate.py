"""ConfirmationService 双人确认、参数绑定、防重放与过期测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from plc_runtime_mcp.safety import ConfirmationError, ConfirmationService


def test_confirmation_requires_distinct_approver_and_secret(tmp_path: Path) -> None:
    no_secret = ConfirmationService(secret="", store_path=tmp_path / "c1.db")
    with pytest.raises(ConfirmationError, match="未配置"):
        no_secret.issue(
            operator="op1",
            approver="op2",
            target="DB1.MotorSpeed",
            value=100,
            device_id="s7:192.168.0.1:0:1",
            audit_id="a1",
        )

    svc = ConfirmationService(secret="s", store_path=tmp_path / "c2.db")
    with pytest.raises(ConfirmationError, match="不同"):
        svc.issue(
            operator="same",
            approver="same",
            target="DB1.MotorSpeed",
            value=100,
            device_id="s7:192.168.0.1:0:1",
            audit_id="a1",
        )


def test_confirmation_one_time_consume_and_binding(
    confirmation_service: ConfirmationService,
) -> None:
    token = confirmation_service.issue(
        operator="op-a",
        approver="op-b",
        target="DB1.MotorSpeed",
        value=1200,
        device_id="s7:192.168.0.1:0:1",
        audit_id="audit-hash-1",
    )

    # 绑定校验：目标/设备/值/操作者任一不匹配即拒绝（且不消费）
    with pytest.raises(ConfirmationError, match="操作者不匹配"):
        confirmation_service.consume(
            token,
            operator="op-c",
            target="DB1.MotorSpeed",
            value=1200,
            device_id="s7:192.168.0.1:0:1",
        )
    with pytest.raises(ConfirmationError, match="值不匹配"):
        confirmation_service.consume(
            token,
            operator="op-a",
            target="DB1.MotorSpeed",
            value=1500,
            device_id="s7:192.168.0.1:0:1",
        )
    with pytest.raises(ConfirmationError, match="设备身份不匹配"):
        confirmation_service.consume(
            token,
            operator="op-a",
            target="DB1.MotorSpeed",
            value=1200,
            device_id="s7:10.0.0.1:0:1",
        )

    # 数值等价（1200 == "1200.0"）可消费一次
    payload = confirmation_service.consume(
        token,
        operator="op-a",
        target="DB1.MotorSpeed",
        value="1200.0",
        device_id="s7:192.168.0.1:0:1",
    )
    assert payload["approver"] == "op-b"

    # 重放必须被 SQLite 原子主键拦截
    with pytest.raises(ConfirmationError, match="已使用"):
        confirmation_service.consume(
            token,
            operator="op-a",
            target="DB1.MotorSpeed",
            value=1200,
            device_id="s7:192.168.0.1:0:1",
        )
