"""S7 地址解析、白名单映射与 SafetyGate 全链路受控写入测试。"""

from __future__ import annotations

from typing import Any, cast

import pytest

from plc_runtime_mcp.config import RuntimeSettings
from plc_runtime_mcp.drivers import parse_s7_address, parse_s7_write_value
from plc_runtime_mcp.server import create_server


def test_s7_address_and_strict_value_parsing() -> None:
    assert parse_s7_address("m0.1") == ("M", 0, 0, 1)
    assert parse_s7_address("MW14") == ("MW", 0, 14, 2)
    assert parse_s7_address("DB1.MD20") == ("MD", 1, 20, 4)
    assert parse_s7_address("DB1.DBX0.0") == ("DBX", 1, 0, 0)
    assert parse_s7_address("db2.dbx3.7") == ("DBX", 2, 3, 7)

    assert parse_s7_write_value("M0.1", "true") is True
    assert parse_s7_write_value("MW14", "1500") == 1500
    assert parse_s7_write_value("MD20", "12.5") == pytest.approx(12.5)

    with pytest.raises(ValueError, match="bool"):
        parse_s7_write_value("M0.1", 1)
    with pytest.raises(ValueError, match="布尔"):
        parse_s7_write_value("MW14", True)
    with pytest.raises(ValueError, match="超出范围"):
        parse_s7_write_value("MW14", 40000)
    with pytest.raises(ValueError, match="0-7"):
        parse_s7_address("M0.8")


@pytest.mark.asyncio
async def test_s7_safe_write_pipeline_end_to_end(
    writable_settings: RuntimeSettings,
) -> None:
    server, ctx = create_server(settings=writable_settings)

    async def _call(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        result: Any = await server.call_tool(tool_name, args)
        structured: Any = getattr(result, "structured_content", None)
        if isinstance(structured, dict):
            return cast(dict[str, Any], structured)
        if isinstance(result, dict):
            return cast(dict[str, Any], result)
        raise AssertionError(f"Unexpected tool result: {result!r}")

    # 1. 尝试写入 DB1.ESTOP → 必须被拒
    estop = await _call(
        "plc_write_tags_safe",
        {"protocol": "s7", "address": "DB1.ESTOP", "value": True},
    )
    assert estop["allowed"] is False
    assert "禁止写入安全标签" in str(estop["reason"])

    # 2. 尝试写入未映射原始地址 MW10 → 必须 fail-closed 被拒
    unmapped = await _call(
        "plc_write_tags_safe",
        {"protocol": "s7", "address": "MW10", "value": 100},
    )
    assert unmapped["allowed"] is False
    assert "未映射" in str(unmapped["reason"])

    # 3. 尝试写入超限值 MW14 (DB1.MotorSpeed) = 9999 → 必须被拒
    over = await _call(
        "plc_write_tags_safe",
        {"protocol": "s7", "address": "MW14", "value": 9999},
    )
    assert over["allowed"] is False
    assert "超出最大值限制" in str(over["reason"])

    # 4. 合法值但缺人工确认令牌 → 被拒并提示 needs_confirmation
    no_tok = await _call(
        "plc_write_tags_safe",
        {
            "protocol": "s7",
            "address": "MW14",
            "value": 1200,
            "operator": "op-a",
        },
    )
    assert no_tok["allowed"] is False
    assert no_tok["needs_confirmation"] is True

    # 5. 携带合法签发的一次性确认令牌写入合法值 → 通过 + 回读一致 + 审计链有效
    token = ctx.safety_gate.confirmation.issue(
        operator="op-a",
        approver="op-b",
        target="DB1.MotorSpeed",
        value=1200,
        device_id=ctx.s7.device_id,
        audit_id="pre-audit",
    )
    ok = await _call(
        "plc_write_tags_safe",
        {
            "protocol": "s7",
            "address": "MW14",
            "value": 1200,
            "operator": "op-a",
            "confirmation_token": token,
        },
    )
    assert ok["allowed"] is True
    assert ok["readback_value"] == 1200
    assert ok["audit_id"]
    assert ctx.safety_gate.audit.verify() is True
