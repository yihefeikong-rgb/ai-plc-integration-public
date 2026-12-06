"""离线多协议仿真器与 MCP 工具端到端调用验收测试。"""

from __future__ import annotations

import json
from typing import Any, cast

import pytest

from plc_runtime_mcp.config import RuntimeSettings
from plc_runtime_mcp.server import create_server


async def _call_tool(
    server: Any, name: str, args: dict[str, Any]
) -> dict[str, Any]:
    raw: Any = await server.call_tool(name, args)
    structured: Any = getattr(raw, "structured_content", None)
    if isinstance(structured, dict):
        return cast(dict[str, Any], structured)
    if isinstance(raw, dict):
        return cast(dict[str, Any], raw)
    raise AssertionError(f"Unexpected MCP call_tool return: {raw!r}")


@pytest.mark.asyncio
async def test_readonly_mcp_tools_across_all_protocols(
    isolated_settings: RuntimeSettings,
) -> None:
    server, _ = create_server(settings=isolated_settings)

    for proto in ("s7", "opcua", "modbus", "melsec"):
        probe = await _call_tool(server, "plc_probe", {"protocol": proto})
        assert probe["reachable"] is True, proto
        assert probe["mode"] == "simulator"

    s7_read = await _call_tool(
        server,
        "plc_read_tags",
        {"protocol": "s7", "addresses": ["DB1.SafetyOK", "MW14"]},
    )
    assert s7_read["ok"] is True
    assert len(s7_read["results"]) == 2

    opcua_read = await _call_tool(
        server,
        "plc_read_tags",
        {"protocol": "opcua", "addresses": ["ns=3;s=DB1.SafetyOK"]},
    )
    assert opcua_read["ok"] is True
    assert opcua_read["results"][0]["value"] is True

    modbus_read = await _call_tool(
        server,
        "plc_read_tags",
        {"protocol": "modbus", "addresses": ["coil:1", "hr:1"]},
    )
    assert modbus_read["ok"] is True
    assert modbus_read["results"][0]["value"] is True
    assert modbus_read["results"][1]["value"] == 1200

    melsec_read = await _call_tool(
        server,
        "plc_read_tags",
        {"protocol": "melsec", "addresses": ["D100", "M100"]},
    )
    assert melsec_read["ok"] is True
    assert melsec_read["results"][0]["value"] == 42

    # OPC UA 地址空间预算截断验证
    browse = await _call_tool(
        server,
        "plc_browse_nodes",
        {"root_node_id": "i=85", "max_depth": 4, "max_nodes": 3},
    )
    assert browse["returned_count"] == 3
    assert browse["truncated_count"] > 0

    sim_status = await _call_tool(server, "plc_plcsim_status", {})
    assert sim_status["ok"] is True
    assert sim_status["plcsim"]["name"] == "factoryio"

    safety_status = await _call_tool(server, "plc_safety_status", {})
    assert safety_status["rules_loaded"] is True
    assert safety_status["audit_chain_valid"] is True
    assert safety_status["write_gate_enabled"] is False
    assert safety_status["real_device_hard_disabled"] is True

    lint_ok = await _call_tool(
        server, "plc_lint_scl", {"scl_code": "IF #a THEN #b := 1; END_IF;"}
    )
    assert lint_ok["ok"] is True

    bad_ladder = await _call_tool(
        server, "plc_validate_ladder", {"ladder_spec_json": json.dumps({"bad": 1})}
    )
    assert bad_ladder["valid"] is False


@pytest.mark.asyncio
async def test_plcsim_control_preview_and_confirmed_execution(
    writable_settings: RuntimeSettings,
) -> None:
    server, _ = create_server(settings=writable_settings)

    preview = await _call_tool(
        server,
        "plc_plcsim_control",
        {"action": "stop", "confirm": False},
    )
    assert preview["ok"] is False
    assert preview["preview"] is True

    stopped = await _call_tool(
        server,
        "plc_plcsim_control",
        {"action": "stop", "confirm": True, "operator": "op-a"},
    )
    assert stopped["ok"] is True
    assert stopped["state"] == "STOP"

    drift = await _call_tool(
        server,
        "plc_plcsim_control",
        {"action": "stop", "instance_name": "other_plc", "confirm": True},
    )
    assert drift["ok"] is False
