"""唯一受控目标绑定（防 IP / OPC UA 端点 / PLCSIM 实例 / profile 漂移）与 L4 禁写测试。"""

from __future__ import annotations

import pytest

from plc_runtime_mcp.config import (
    RuntimeSettings,
    TargetConfigurationError,
    approved_opcua_endpoint,
    require_control_ip,
    require_opcua_endpoint,
    require_plcsim_instance,
    validate_control_target,
)
from plc_runtime_mcp.safety import RiskLevel, SafetyGate


def test_default_control_target_valid(isolated_settings: RuntimeSettings) -> None:
    target = validate_control_target(isolated_settings)
    assert target.profile == "isolated_plcsim_v21"
    assert target.tia_version == "V21"
    assert target.plc_ip == "192.168.0.1"
    assert target.plcsim_instance == "factoryio"
    assert approved_opcua_endpoint(target) == "opc.tcp://192.168.0.1:4840"


def test_profile_version_ip_and_project_drift_rejected() -> None:
    with pytest.raises(TargetConfigurationError, match="profile"):
        validate_control_target(RuntimeSettings(PLC_TARGET_PROFILE="prod_line_1"))

    with pytest.raises(TargetConfigurationError, match="tia_version"):
        validate_control_target(RuntimeSettings(TIA_VERSION="V18"))

    with pytest.raises(TargetConfigurationError, match="plc_ip"):
        validate_control_target(RuntimeSettings(PLCSIM_TARGET_IP="10.0.0.5"))

    with pytest.raises(TargetConfigurationError, match="project_path"):
        validate_control_target(RuntimeSettings(TIA_PROJECT_PATH="prod_line.ap21"))


def test_ip_instance_and_opcua_endpoint_guards(
    isolated_settings: RuntimeSettings,
) -> None:
    require_control_ip("192.168.0.1", settings=isolated_settings)
    with pytest.raises(TargetConfigurationError):
        require_control_ip("192.168.0.99", settings=isolated_settings)

    require_plcsim_instance("factoryio", settings=isolated_settings)
    with pytest.raises(TargetConfigurationError):
        require_plcsim_instance("prod_cpu", settings=isolated_settings)

    require_opcua_endpoint("opc.tcp://192.168.0.1:4840", settings=isolated_settings)
    with pytest.raises(TargetConfigurationError) as exc_info:
        require_opcua_endpoint(
            "opc.tcp://admin:{{PASSWORD_dmnj765u}}@192.168.0.1:4840/evil",
            settings=isolated_settings,
        )
    # 凭据不得回显到错误消息中
    assert "supersecret" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_l4_real_device_write_is_hard_disabled(safety_gate: SafetyGate) -> None:
    called = False

    async def _write() -> None:
        nonlocal called
        called = True

    res = await safety_gate.execute_safe_write(
        protocol="s7",
        tag_name="DB2.Setpoint",
        value=10,
        device_id="s7:192.168.0.1:0:1",
        write_fn=_write,
        target_ip="192.168.0.1",
        risk_level=RiskLevel.L4_REAL_DEVICE,
    )
    assert res.allowed is False
    assert "硬禁用" in res.reason
    assert called is False
