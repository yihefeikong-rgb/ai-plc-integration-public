"""live 模式下安全位映射、S7/OPC UA Mock 安全位读取与 PLCSIM 接口解耦测试。"""

from __future__ import annotations

import json
import sys
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest

from plc_runtime_mcp.config import RuntimeSettings, TargetConfigurationError
from plc_runtime_mcp.drivers import OpcUaDriver, PlcsimBackend, PlcsimDriver, S7Driver
from plc_runtime_mcp.safety import AuditLogger, PersistentFuse, WriteValidator
from plc_runtime_mcp.server import create_server


def _write_rules_with_safety_map(path: Path, safety_map_yaml: str) -> Path:
    path.write_text(
        f"""
s7_write_addresses:
  "M0.1":
    target: "DB1.MOTOR_RUN"
    type: "bool"
  "MW14":
    target: "DB1.MotorSpeed"
    type: "int16"

{safety_map_yaml}

write_rules:
  - target: "DB1.MOTOR_RUN"
    require_bits: ["DB1.SafetyOK", "DB1.EmergencyStopOff"]
  - target: "DB1.MotorSpeed"
    min_value: 0
    max_value: 3000
    require_bits: ["DB1.SafetyOK", "DB1.EmergencyStopOff"]
""".lstrip(),
        encoding="utf-8",
    )
    return path


def test_safety_bit_addresses_mapping_and_unmapped_fallback(
    tmp_path: Path, audit_logger: AuditLogger
) -> None:
    rules_path = _write_rules_with_safety_map(
        tmp_path / "rules.yml",
        """
safety_bit_addresses:
  "DB1.SafetyOK":
    s7: "DB1.DBX0.0"
    opcua: "ns=3;s=DB1.SafetyOK"
  "DB1.EmergencyStopOff": "DB1.DBX0.1"
""".strip(),
    )
    seen_s7: list[str] = []
    seen_opcua: list[str] = []

    def _s7_reader(addr: str) -> bool | None:
        seen_s7.append(addr)
        return addr in {"DB1.DBX0.0", "DB1.DBX0.1"}

    def _opcua_reader(addr: str) -> bool | None:
        seen_opcua.append(addr)
        return addr == "ns=3;s=DB1.SafetyOK"

    fuse = PersistentFuse(tmp_path / "fuse.json", max_errors=10, audit_logger=audit_logger)
    validator = WriteValidator(
        rules_path=rules_path,
        fuse=fuse,
        bit_reader=_s7_reader,
    )
    assert validator.rules_loaded is True
    res_s7 = validator.validate("DB1.MOTOR_RUN", True, protocol="s7")
    assert res_s7.allowed is True
    assert seen_s7 == ["DB1.DBX0.0", "DB1.DBX0.1"]

    # 切换到 opcua：EmergencyStopOff 仅含 S7 默认地址、未配置 opcua NodeId
    # 因此保持原符号名并 fail-closed
    validator.set_bit_reader(_opcua_reader)
    res_opcua = validator.validate("DB1.MOTOR_RUN", True, protocol="opcua")
    assert res_opcua.allowed is False
    assert seen_opcua == ["ns=3;s=DB1.SafetyOK", "DB1.EmergencyStopOff"]

    # 非法 YAML safety_bit_addresses 格式 → fail-closed（loaded=False）
    bad_rules = tmp_path / "bad_rules.yml"
    bad_rules.write_text(
        "write_rules:\n  - target: DB1.MOTOR_RUN\nsafety_bit_addresses: ['not-a-dict']\n",
        encoding="utf-8",
    )
    bad_validator = WriteValidator(
        rules_path=bad_rules,
        fuse=PersistentFuse(tmp_path / "f2.json", max_errors=3, audit_logger=audit_logger),
        bit_reader=lambda _: True,
    )
    assert bad_validator.rules_loaded is False
    assert bad_validator.validate("DB1.MOTOR_RUN", True).allowed is False


@pytest.mark.asyncio
async def test_mock_snap7_live_dbx_safety_bits_through_safety_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rules_path = _write_rules_with_safety_map(
        tmp_path / "s7_live_rules.yml",
        """
safety_bit_addresses:
  "DB1.SafetyOK":
    s7: "DB1.DBX0.0"
  "DB1.EmergencyStopOff":
    s7: "DB1.DBX0.1"
""".strip(),
    )

    state: dict[str, Any] = {
        "db1_byte0": 0b00000011,  # bit0=SafetyOK=True, bit1=EmergencyStopOff=True
        "mw14": 1000,
        "raise_on_db_read": False,
        "connected_to": None,
    }

    class _FakeSnap7Client:
        def connect(self, ip: str, rack: int, slot: int) -> None:
            state["connected_to"] = (ip, rack, slot)

        def db_read(self, db_num: int, start: int, size: int) -> bytearray:
            if state["raise_on_db_read"]:
                raise RuntimeError("mock snap7 read timeout")
            if db_num == 1 and start == 0 and size == 1:
                return bytearray([int(state["db1_byte0"])])
            if db_num == 0 and size == 2:
                return bytearray(int(state["mw14"]).to_bytes(2, "big", signed=True))
            return bytearray(size)

        def mb_read(self, start: int, size: int) -> bytearray:
            if start == 14 and size == 2:
                return bytearray(int(state["mw14"]).to_bytes(2, "big", signed=True))
            return bytearray(size)

        def mb_write(self, start: int, size: int, data: bytearray) -> None:
            if start == 14 and size == 2:
                state["mw14"] = int.from_bytes(data[:2], "big", signed=True)

    fake_snap7 = types.ModuleType("snap7")
    fake_snap7_client = types.ModuleType("snap7.client")
    fake_snap7_util = types.ModuleType("snap7.util")

    cast(Any, fake_snap7_client).Client = _FakeSnap7Client
    cast(Any, fake_snap7).client = fake_snap7_client

    def _get_bool(buf: bytearray, byte_idx: int, bit_idx: int) -> bool:
        return bool(buf[byte_idx] & (1 << bit_idx))

    def _get_int(buf: bytearray, byte_idx: int) -> int:
        return int.from_bytes(buf[byte_idx : byte_idx + 2], "big", signed=True)

    def _set_int(buf: bytearray, byte_idx: int, value: int) -> None:
        buf[byte_idx : byte_idx + 2] = int(value).to_bytes(2, "big", signed=True)

    cast(Any, fake_snap7_util).get_bool = _get_bool
    cast(Any, fake_snap7_util).get_int = _get_int
    cast(Any, fake_snap7_util).set_int = _set_int

    monkeypatch.setitem(sys.modules, "snap7", fake_snap7)
    monkeypatch.setitem(sys.modules, "snap7.client", fake_snap7_client)
    monkeypatch.setitem(sys.modules, "snap7.util", fake_snap7_util)

    settings = RuntimeSettings(
        PLC_ALLOW_WRITE="true",
        PLC_DRIVER_MODE="live",
        INTERLOCK_RULES_PATH=str(rules_path),
        AUDIT_LOG_PATH=str(tmp_path / "audit.log"),
        FUSE_STATE_PATH=str(tmp_path / "fuse.json"),
        AUDIT_HMAC_KEY="test-s7-live-hmac",
        SAFETY_CONFIRMATION_SECRET="test-s7-live-confirm",
        SAFETY_CONFIRMATION_STORE=str(tmp_path / "confirm.sqlite3"),
        SAFETY_MAX_CONSECUTIVE_ERRORS="10",
    )
    _, ctx = create_server(settings=settings)

    # 未映射符号在 live 模式下直接 fail-closed 返回 None
    assert ctx.s7.read_safety_bit_sync("DB1.SafetyOK") is None
    assert ctx.s7.read_safety_bit_sync("DB1.DBX0.0") is True
    assert ctx.s7.read_safety_bit_sync("DB1.DBX0.1") is True

    # 1. 双安全位为 True → 携带令牌通过 SafetyGate 写入成功
    token = ctx.safety_gate.confirmation.issue(
        operator="op-a",
        approver="op-b",
        target="DB1.MotorSpeed",
        value=1200,
        device_id=ctx.s7.device_id,
        audit_id="s7-live-1",
    )
    ok_res = await ctx.safety_gate.execute_safe_write(
        protocol="s7",
        tag_name="DB1.MotorSpeed",
        value=1200,
        device_id=ctx.s7.device_id,
        write_fn=lambda: ctx.s7.write_tag("MW14", 1200),
        readback_fn=lambda: ctx.s7.read_tag("MW14"),
        operator="op-a",
        confirmation_token=token,
        target_ip="192.168.0.1",
    )
    assert ok_res.allowed is True
    assert state["mw14"] == 1200
    assert state["connected_to"] == ("192.168.0.1", 0, 1)

    # 2. DB1.DBX0.1 (EmergencyStopOff) 为 False → 拒写且锁存
    state["db1_byte0"] = 0b00000001
    token2 = ctx.safety_gate.confirmation.issue(
        operator="op-a",
        approver="op-b",
        target="DB1.MotorSpeed",
        value=1100,
        device_id=ctx.s7.device_id,
        audit_id="s7-live-2",
    )
    estop_res = await ctx.safety_gate.execute_safe_write(
        protocol="s7",
        tag_name="DB1.MotorSpeed",
        value=1100,
        device_id=ctx.s7.device_id,
        write_fn=lambda: ctx.s7.write_tag("MW14", 1100),
        operator="op-a",
        confirmation_token=token2,
        target_ip="192.168.0.1",
    )
    assert estop_res.allowed is False
    assert "安全回路" in estop_res.reason
    assert ctx.safety_gate.estop_latch.is_latched is True

    # 恢复安全位并显式重新确认后，再验证 db_read 异常 fail-closed
    state["db1_byte0"] = 0b00000011
    ctx.safety_gate.estop_latch.confirm_recovery(safety_ok=True)
    state["raise_on_db_read"] = True
    assert ctx.s7.read_safety_bit_sync("DB1.DBX0.0") is None

    err_res = await ctx.safety_gate.execute_safe_write(
        protocol="s7",
        tag_name="DB1.MotorSpeed",
        value=1000,
        device_id=ctx.s7.device_id,
        write_fn=lambda: ctx.s7.write_tag("MW14", 1000),
        operator="op-a",
        confirmation_token=token2,
        target_ip="192.168.0.1",
    )
    assert err_res.allowed is False
    assert "读取失败" in err_res.reason

    # 新建独立 S7Driver 验证 db_read 异常仍严格 fail-closed，以及非法 SAFETY_BIT_ADDRESSES 阻断加载
    s7_direct = S7Driver(settings=settings)
    assert s7_direct.read_safety_bit_sync("DB1.DBX0.0") is None

    bad_env_settings = RuntimeSettings(
        PLC_ALLOW_WRITE="true",
        INTERLOCK_RULES_PATH=str(rules_path),
        AUDIT_LOG_PATH=str(tmp_path / "bad_audit.log"),
        FUSE_STATE_PATH=str(tmp_path / "bad_fuse.json"),
        AUDIT_HMAC_KEY="test-bad-hmac",
        SAFETY_BIT_ADDRESSES="{invalid-json",
    )
    _, bad_ctx = create_server(settings=bad_env_settings)
    assert bad_ctx.safety_gate.validator.rules_loaded is False


@dataclass
class _FakeStatusCode:
    name: str
    value: int

    def is_good(self) -> bool:
        return self.name == "Good" and self.value == 0


@dataclass
class _FakeVariant:
    Value: Any


@dataclass
class _FakeDataValue:
    Value: _FakeVariant
    StatusCode: _FakeStatusCode


@pytest.mark.asyncio
async def test_mock_asyncua_live_safety_bits_through_safety_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rules_path = _write_rules_with_safety_map(
        tmp_path / "opcua_live_rules.yml",
        """
safety_bit_addresses:
  "DB1.SafetyOK":
    opcua: "ns=3;s=DB1.SafetyOK"
  "DB1.EmergencyStopOff":
    opcua: "ns=3;s=DB1.EmergencyStopOff"
""".strip(),
    )

    ua_state: dict[str, Any] = {
        "nodes": {
            "ns=3;s=DB1.SafetyOK": (True, "Good", 0),
            "ns=3;s=DB1.EmergencyStopOff": (True, "Good", 0),
            "ns=3;s=DB1.MotorSpeed": (0, "Good", 0),
        },
        "disconnect": False,
        "written": [],
    }

    class _FakeUaNode:
        def __init__(self, node_id: str) -> None:
            self._node_id = node_id

        async def read_data_value(self) -> _FakeDataValue:
            if ua_state["disconnect"]:
                raise ConnectionError("mock asyncua disconnected")
            val, status_name, status_val = ua_state["nodes"][self._node_id]
            return _FakeDataValue(
                Value=_FakeVariant(Value=val),
                StatusCode=_FakeStatusCode(name=status_name, value=status_val),
            )

        async def read_value(self) -> Any:
            if ua_state["disconnect"]:
                raise ConnectionError("mock asyncua disconnected")
            return ua_state["nodes"][self._node_id][0]

        async def write_value(self, value: Any) -> None:
            ua_state["written"].append((self._node_id, value))
            ua_state["nodes"][self._node_id] = (value, "Good", 0)

    class _FakeUaClient:
        def __init__(self, url: str) -> None:
            self.url = url

        async def __aenter__(self) -> _FakeUaClient:
            if ua_state["disconnect"]:
                raise ConnectionError("mock asyncua connect failed")
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        def get_node(self, node_id: str) -> _FakeUaNode:
            return _FakeUaNode(node_id)

    fake_asyncua = types.ModuleType("asyncua")
    cast(Any, fake_asyncua).Client = _FakeUaClient
    monkeypatch.setitem(sys.modules, "asyncua", fake_asyncua)

    settings = RuntimeSettings(
        PLC_ALLOW_WRITE="true",
        PLC_DRIVER_MODE="live",
        INTERLOCK_RULES_PATH=str(rules_path),
        AUDIT_LOG_PATH=str(tmp_path / "ua_audit.log"),
        FUSE_STATE_PATH=str(tmp_path / "ua_fuse.json"),
        AUDIT_HMAC_KEY="test-ua-live-hmac",
        SAFETY_CONFIRMATION_SECRET="test-ua-live-confirm",
        SAFETY_CONFIRMATION_STORE=str(tmp_path / "ua_confirm.sqlite3"),
        SAFETY_MAX_CONSECUTIVE_ERRORS="10",
    )
    _, ctx = create_server(settings=settings)

    # 未映射纯符号名在 live 模式下必须 fail-closed 返回 None
    assert await ctx.opcua.read_safety_bit_async("DB1.SafetyOK") is None
    assert await ctx.opcua.read_safety_bit_async("ns=3;s=DB1.SafetyOK") is True

    # 1. Good + True → 放行写入
    tok1 = ctx.safety_gate.confirmation.issue(
        operator="op-a",
        approver="op-b",
        target="DB1.MotorSpeed",
        value=900,
        device_id=ctx.opcua.device_id,
        audit_id="ua-live-1",
    )
    ok = await ctx.safety_gate.execute_safe_write(
        protocol="opcua",
        tag_name="DB1.MotorSpeed",
        value=900,
        device_id=ctx.opcua.device_id,
        write_fn=lambda: ctx.opcua.write_tag("ns=3;s=DB1.MotorSpeed", 900),
        readback_fn=lambda: ctx.opcua.read_tag("ns=3;s=DB1.MotorSpeed"),
        operator="op-a",
        confirmation_token=tok1,
        opcua_endpoint=ctx.opcua.endpoint,
    )
    assert ok.allowed is True
    assert ("ns=3;s=DB1.MotorSpeed", 900) in ua_state["written"]

    # 2. 安全位为 False → 拒写并锁存
    ua_state["nodes"]["ns=3;s=DB1.EmergencyStopOff"] = (False, "Good", 0)
    tok2 = ctx.safety_gate.confirmation.issue(
        operator="op-a",
        approver="op-b",
        target="DB1.MotorSpeed",
        value=800,
        device_id=ctx.opcua.device_id,
        audit_id="ua-live-2",
    )
    blocked = await ctx.safety_gate.execute_safe_write(
        protocol="opcua",
        tag_name="DB1.MotorSpeed",
        value=800,
        device_id=ctx.opcua.device_id,
        write_fn=lambda: ctx.opcua.write_tag("ns=3;s=DB1.MotorSpeed", 800),
        operator="op-a",
        confirmation_token=tok2,
        opcua_endpoint=ctx.opcua.endpoint,
    )
    assert blocked.allowed is False
    assert "安全回路" in blocked.reason

    # 3. 质量码 Bad（即使值看起来是 True）→ fail-closed 返回 None 并拒写
    ua_state["nodes"]["ns=3;s=DB1.EmergencyStopOff"] = (True, "Good", 0)
    ctx.safety_gate.estop_latch.confirm_recovery(safety_ok=True)
    ua_state["nodes"]["ns=3;s=DB1.SafetyOK"] = (True, "BadCommunicationError", 0x80050000)
    assert await ctx.opcua.read_safety_bit_async("ns=3;s=DB1.SafetyOK") is None

    bad_status_res = await ctx.safety_gate.execute_safe_write(
        protocol="opcua",
        tag_name="DB1.MotorSpeed",
        value=800,
        device_id=ctx.opcua.device_id,
        write_fn=lambda: ctx.opcua.write_tag("ns=3;s=DB1.MotorSpeed", 800),
        operator="op-a",
        confirmation_token=tok2,
        opcua_endpoint=ctx.opcua.endpoint,
    )
    assert bad_status_res.allowed is False

    # 4. 非布尔值（例如整数 1）→ 严格 fail-closed 返回 None
    ctx.safety_gate.estop_latch.confirm_recovery(safety_ok=True)
    ua_state["nodes"]["ns=3;s=DB1.SafetyOK"] = (1, "Good", 0)
    assert await ctx.opcua.read_safety_bit_async("ns=3;s=DB1.SafetyOK") is None

    # 5. 断连异常 → fail-closed 返回 None 并拒写
    ua_state["nodes"]["ns=3;s=DB1.SafetyOK"] = (True, "Good", 0)
    ua_state["disconnect"] = True
    assert await ctx.opcua.read_safety_bit_async("ns=3;s=DB1.SafetyOK") is None
    disc_res = await ctx.safety_gate.execute_safe_write(
        protocol="opcua",
        tag_name="DB1.MotorSpeed",
        value=800,
        device_id=ctx.opcua.device_id,
        write_fn=lambda: ctx.opcua.write_tag("ns=3;s=DB1.MotorSpeed", 800),
        operator="op-a",
        confirmation_token=tok2,
        opcua_endpoint=ctx.opcua.endpoint,
    )
    assert disc_res.allowed is False

    # 6. 验证 OpcUaDriver 支持注入异步 reader
    async def _custom_async_reader(node_id: str) -> bool | None:
        return node_id == "ns=3;s=DB1.SafetyOK"

    custom_driver = OpcUaDriver(settings=settings, safety_bit_reader=_custom_async_reader)
    assert await custom_driver.read_safety_bit_async("ns=3;s=DB1.SafetyOK") is True


def test_plcsim_backend_protocol_live_injection_and_fail_closed(
    tmp_path: Path,
) -> None:
    # 1. 默认 live 模式未配置 PLCSIM_ADV_DIR → fail-closed 返回明确错误
    live_no_dir = RuntimeSettings(
        PLC_DRIVER_MODE="live",
        PLCSIM_ADV_DIR="",
        INTERLOCK_RULES_PATH=str(tmp_path / "unused.yml"),
    )
    default_live = PlcsimDriver(settings=live_no_dir)
    assert default_live.status().state == "UNKNOWN"
    no_dir_res = default_live.control(action="start", confirm=True)
    assert no_dir_res["ok"] is False
    assert "fail-closed" in str(no_dir_res["error"])

    # 2. 注入 Fake PlcsimBackend 验证 start / stop / restore_golden 的预览确认与防漂移
    class _FakePlcsimBackend:
        def __init__(self) -> None:
            self.state = "STOP"
            self.calls: list[tuple[str, str, str]] = []

        def get_status(self, instance_name: str, ip: str) -> str:
            self.calls.append(("get_status", instance_name, ip))
            return self.state

        def start(self, instance_name: str, ip: str) -> str:
            self.calls.append(("start", instance_name, ip))
            self.state = "RUN"
            return self.state

        def stop(self, instance_name: str, ip: str) -> str:
            self.calls.append(("stop", instance_name, ip))
            self.state = "STOP"
            return self.state

        def restore_golden(self, instance_name: str, ip: str) -> str:
            self.calls.append(("restore_golden", instance_name, ip))
            self.state = "RUN_RESTORED"
            return self.state

    fake_backend = _FakePlcsimBackend()
    assert isinstance(fake_backend, PlcsimBackend)
    driver = PlcsimDriver(settings=live_no_dir, backend=fake_backend)

    # 未传 confirm=True → 返回预览，不触发后端动作
    preview = driver.control(action="start", confirm=False)
    assert preview["ok"] is False
    assert preview["preview"] is True
    assert fake_backend.calls == []

    # 白名单防漂移（非 factoryio 实例或非 192.168.0.1 IP 直接拒绝）
    with pytest.raises(TargetConfigurationError):
        driver.control(action="start", instance_name="prod_cpu", confirm=True)
    with pytest.raises(TargetConfigurationError):
        driver.control(action="start", ip="10.0.0.8", confirm=True)
    assert fake_backend.calls == []

    # 确认执行 start / stop / restore_golden
    started = driver.control(action="start", confirm=True)
    assert started["ok"] is True
    assert started["state"] == "RUN"
    assert driver.status().state == "RUN"

    stopped = driver.control(action="stop", confirm=True)
    assert stopped["ok"] is True
    assert stopped["state"] == "STOP"

    restored = driver.control(action="restore_golden", confirm=True)
    assert restored["ok"] is True
    assert restored["state"] == "RUN_RESTORED"

    # 验证 SAFETY_BIT_ADDRESSES JSON 环境变量解析
    env_settings = RuntimeSettings(
        SAFETY_BIT_ADDRESSES=json.dumps({"DB1.SafetyOK": {"s7": "DB1.DBX0.0"}})
    )
    assert env_settings.parsed_safety_bit_addresses()["DB1.SAFETYOK"].s7 == "DB1.DBX0.0"
