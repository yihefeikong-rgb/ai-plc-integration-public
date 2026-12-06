"""跨语言双 MCP（runtime-mcp Python + tia-mcp C#）真实 Stdio JSON-RPC 端到端离线测试。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent

from plc_runtime_mcp.config import find_repo_root
from plc_runtime_mcp.safety import AuditLogger, ConfirmationService


def _repo_root() -> Path:
    return find_repo_root()


def _load_contract() -> dict[str, Any]:
    raw: Any = json.loads(
        (_repo_root() / "contracts" / "tool_annotations.json").read_text(
            encoding="utf-8"
        )
    )
    return cast(dict[str, Any], raw)


def _runtime_server_command() -> tuple[str, list[str]]:
    exe = shutil.which("plc-runtime-mcp")
    if exe:
        return exe, []
    return sys.executable, ["-m", "plc_runtime_mcp.server"]


def _extract_payload(call_result: Any) -> dict[str, Any]:
    structured: Any = getattr(call_result, "structuredContent", None)
    if structured is None:
        structured = getattr(call_result, "structured_content", None)
    if isinstance(structured, dict):
        return {str(k): v for k, v in cast(dict[str, Any], structured).items()}

    content_obj: Any = getattr(call_result, "content", None)
    items: list[Any] = (
        list(cast(list[Any], content_obj)) if isinstance(content_obj, list) else []
    )
    for item in items:
        if isinstance(item, TextContent):
            parsed: Any = json.loads(item.text)
            if isinstance(parsed, dict):
                return {str(k): v for k, v in cast(dict[str, Any], parsed).items()}
    raise AssertionError(f"无法解析 MCP 工具返回载荷: {call_result!r}")


def _assert_tools_match_contract(
    tools: list[Any],
    contract_tools: dict[str, Any],
    *,
    write_enabled: bool,
) -> None:
    expected = {
        name: cast(dict[str, Any], meta)
        for name, meta in contract_tools.items()
        if write_enabled or bool(cast(dict[str, Any], meta)["default_registered"])
    }
    by_name = {t.name: t for t in tools}
    assert set(by_name.keys()) == set(expected.keys())

    for name, meta in expected.items():
        ann = by_name[name].annotations
        assert ann is not None, f"工具 {name} 缺少 ToolAnnotations"
        exp_ann = cast(dict[str, bool], meta["annotations"])
        assert ann.read_only_hint is exp_ann["readOnlyHint"], name
        assert ann.destructive_hint is exp_ann["destructiveHint"], name
        assert ann.idempotent_hint is exp_ann["idempotentHint"], name
        assert ann.open_world_hint is exp_ann["openWorldHint"], name


@pytest.fixture(scope="module")
def built_tia_server() -> Path:
    repo = _repo_root()
    csproj = repo / "tia-mcp" / "src" / "TiaMcp.Server" / "TiaMcp.Server.csproj"
    proc = subprocess.run(
        ["dotnet", "build", str(csproj), "--framework", "net8.0", "--nologo", "-v", "q"],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"构建 TiaMcp.Server 失败:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return csproj


def _build_runtime_env(
    tmp_path: Path,
    *,
    allow_write: bool,
    audit_key: str,
    confirm_secret: str,
) -> dict[str, str]:
    repo = _repo_root()
    env = dict(os.environ)
    env["PLC_ALLOW_WRITE"] = "true" if allow_write else "false"
    env["RUNTIME_ALLOW_WRITE"] = "false"
    env["PLC_DRIVER_MODE"] = "simulator"
    env["PLC_TARGET_PROFILE"] = "isolated_plcsim_v21"
    env["TIA_VERSION"] = "V21"
    env["TIA_PROJECT_PATH"] = "demo_V21.ap21"
    env["PLCSIM_INSTANCE"] = "factoryio"
    env["PLCSIM_TARGET_IP"] = "192.168.0.1"
    env["TIA_DEVICE_NAME"] = "S7-1500/ET200MP station_1"
    env["INTERLOCK_RULES_PATH"] = str(repo / "config" / "interlock-rules.yml")
    env["AUDIT_LOG_PATH"] = str(tmp_path / "audit.log")
    env["FUSE_STATE_PATH"] = str(tmp_path / "fuse_state.json")
    env["AUDIT_HMAC_KEY"] = audit_key
    env["SAFETY_CONFIRMATION_SECRET"] = confirm_secret
    env["SAFETY_CONFIRMATION_STORE"] = str(tmp_path / "confirmations.sqlite3")
    env["SAFETY_MAX_CONSECUTIVE_ERRORS"] = "3"
    env["SAFETY_WRITE_CONFIRM"] = "true"
    return env


def _build_tia_params(
    csproj: Path,
    snapshot_dir: Path,
    *,
    allow_write: bool,
) -> StdioServerParameters:
    repo = _repo_root()
    args = [
        "run",
        "--no-build",
        "--project",
        str(csproj),
        "--framework",
        "net8.0",
        "--",
        "--fake-session",
        "--snapshot-dir",
        str(snapshot_dir),
    ]
    if allow_write:
        args.append("--allow-write")
    env = dict(os.environ)
    env.pop("TIA_PROJECT_PATH", None)
    return StdioServerParameters(
        command="dotnet",
        args=args,
        env=env,
        cwd=str(repo),
    )


@pytest.mark.asyncio
async def test_e2e_dual_mcp_readonly_gates_match_contract(
    tmp_path: Path, built_tia_server: Path
) -> None:
    """默认只读模式：双 MCP 均不得暴露任何写工具，且注解与 contracts/tool_annotations.json 一致。"""
    contract = _load_contract()
    servers_contract = cast(dict[str, Any], contract["servers"])
    rt_contract = cast(dict[str, Any], servers_contract["runtime-mcp"]["tools"])
    tia_contract = cast(dict[str, Any], servers_contract["tia-mcp"]["tools"])

    rt_cmd, rt_args = _runtime_server_command()
    rt_params = StdioServerParameters(
        command=rt_cmd,
        args=rt_args,
        env=_build_runtime_env(
            tmp_path / "rt-ro",
            allow_write=False,
            audit_key="e2e-ro-hmac",
            confirm_secret="e2e-ro-confirm",
        ),
        cwd=str(_repo_root() / "runtime-mcp"),
    )
    async with stdio_client(rt_params) as (rt_read, rt_write), ClientSession(
        rt_read, rt_write
    ) as rt_session:
        await rt_session.initialize()
        rt_list = await rt_session.list_tools()
        _assert_tools_match_contract(rt_list.tools, rt_contract, write_enabled=False)

    tia_params = _build_tia_params(
        built_tia_server, tmp_path / "tia-ro-snaps", allow_write=False
    )
    async with stdio_client(tia_params) as (tia_read, tia_write), ClientSession(
        tia_read, tia_write
    ) as tia_session:
        await tia_session.initialize()
        tia_list = await tia_session.list_tools()
        _assert_tools_match_contract(tia_list.tools, tia_contract, write_enabled=False)

        inspect_res = _extract_payload(
            await tia_session.call_tool("tia_project_inspect", {})
        )
        assert inspect_res["connected"] is True
        assert inspect_res["readOnlyMode"] is True


@pytest.mark.asyncio
async def test_e2e_dual_mcp_full_industrial_workflow_over_stdio(
    tmp_path: Path, built_tia_server: Path
) -> None:
    """开启读写隔离仿真模式，通过真实 Stdio JSON-RPC 串行跑通完整双 MCP 工业闭环。"""
    repo = _repo_root()
    contract = _load_contract()
    servers_contract = cast(dict[str, Any], contract["servers"])
    rt_contract = cast(dict[str, Any], servers_contract["runtime-mcp"]["tools"])
    tia_contract = cast(dict[str, Any], servers_contract["tia-mcp"]["tools"])

    rt_state_dir = tmp_path / "rt-rw"
    rt_state_dir.mkdir(parents=True, exist_ok=True)
    audit_key = "e2e-rw-hmac-key"
    confirm_secret = "e2e-rw-confirm-secret"
    confirm_store = rt_state_dir / "confirmations.sqlite3"
    audit_log_path = rt_state_dir / "audit.log"

    rt_cmd, rt_args = _runtime_server_command()
    rt_params = StdioServerParameters(
        command=rt_cmd,
        args=rt_args,
        env=_build_runtime_env(
            rt_state_dir,
            allow_write=True,
            audit_key=audit_key,
            confirm_secret=confirm_secret,
        ),
        cwd=str(repo / "runtime-mcp"),
    )
    tia_params = _build_tia_params(
        built_tia_server, tmp_path / "tia-rw-snaps", allow_write=True
    )

    async with (
        stdio_client(rt_params) as (rt_read, rt_write),
        ClientSession(rt_read, rt_write) as rt_session,
        stdio_client(tia_params) as (tia_read, tia_write),
        ClientSession(tia_read, tia_write) as tia_session,
    ):
        # 1. 双端 initialize + tools/list 契约一致性检查
        await rt_session.initialize()
        await tia_session.initialize()
        _assert_tools_match_contract(
            (await rt_session.list_tools()).tools, rt_contract, write_enabled=True
        )
        _assert_tools_match_contract(
            (await tia_session.list_tools()).tools, tia_contract, write_enabled=True
        )

        # 2. SCL 链：静态检查 → 错码自动回滚 → 合法 SCL 导入 → OB1 挂载 → tia_undo 回滚
        template_scl = (
            repo / "skills" / "siemens-scl" / "templates" / "conveyor-with-timer.scl"
        ).read_text(encoding="utf-8")
        tpl_lint = _extract_payload(
            await rt_session.call_tool("plc_lint_scl", {"scl_code": template_scl})
        )
        assert tpl_lint["ok"] is True
        assert tpl_lint["issue_count"] == 0

        # 2a. 故意导入带编译错误的 SCL 到已有块 MotorCtrl_FB → 触发 rolledBack=true
        before_read = _extract_payload(
            await tia_session.call_tool(
                "tia_plc_read", {"kind": "block_source", "name": "MotorCtrl_FB"}
            )
        )
        bad_scl = (
            'FUNCTION_BLOCK "MotorCtrl_FB"\n'
            "BEGIN\n"
            "    SYNTAX_ERROR\n"
            "END_FUNCTION_BLOCK\n"
        )
        bad_write = _extract_payload(
            await tia_session.call_tool(
                "tia_block_write",
                {
                    "blockName": "MotorCtrl_FB",
                    "format": "scl",
                    "content": bad_scl,
                },
            )
        )
        assert bad_write["ok"] is False, bad_write
        assert bad_write["rolledBack"] is True, bad_write
        after_rollback_read = _extract_payload(
            await tia_session.call_tool(
                "tia_plc_read", {"kind": "block_source", "name": "MotorCtrl_FB"}
            )
        )
        assert after_rollback_read["source"] == before_read["source"]

        # 2b. 合法 SCL 先过 plc_lint_scl 再导入 tia_block_write
        valid_fb_scl = (
            'FUNCTION_BLOCK "E2EConveyorFB"\n'
            "TITLE = E2E Conveyor Control\n"
            "{ S7_Optimized_Access := 'TRUE' }\n"
            "VERSION : 0.1\n"
            "VAR\n"
            "    mActive : Bool;\n"
            "END_VAR\n"
            "BEGIN\n"
            "    IF NOT #mActive THEN\n"
            "        #mActive := TRUE;\n"
            "    END_IF;\n"
            "END_FUNCTION_BLOCK\n"
        )
        good_lint = _extract_payload(
            await rt_session.call_tool("plc_lint_scl", {"scl_code": valid_fb_scl})
        )
        assert good_lint["ok"] is True, good_lint

        good_write = _extract_payload(
            await tia_session.call_tool(
                "tia_block_write",
                {
                    "blockName": "E2EConveyorFB",
                    "format": "scl",
                    "content": valid_fb_scl,
                },
            )
        )
        assert good_write["ok"] is True, good_write
        assert good_write["rolledBack"] is False, good_write

        # 2c. 挂载到 OB1 → 随后通过 tia_undo 回滚 OB1 变更
        main_before = _extract_payload(
            await tia_session.call_tool(
                "tia_plc_read", {"kind": "block_source", "name": "Main"}
            )
        )
        wire_res = _extract_payload(
            await tia_session.call_tool(
                "tia_ob1_wire_fb", {"fbNames": ["E2EConveyorFB"]}
            )
        )
        assert wire_res["ok"] is True, wire_res
        assert wire_res["rolledBack"] is False, wire_res
        main_wired = _extract_payload(
            await tia_session.call_tool(
                "tia_plc_read", {"kind": "block_source", "name": "Main"}
            )
        )
        assert "E2EConveyorFB" in str(main_wired["source"])

        undo_res = _extract_payload(
            await tia_session.call_tool(
                "tia_undo", {"snapshotId": wire_res["snapshotId"]}
            )
        )
        assert undo_res["ok"] is True
        assert undo_res["restored"] is True
        main_restored = _extract_payload(
            await tia_session.call_tool(
                "tia_plc_read", {"kind": "block_source", "name": "Main"}
            )
        )
        assert main_restored["source"] == main_before["source"]

        # 3. LAD 链：plc_validate_ladder → tia_ladder_generate_xml
        ladder_json = (
            repo / "skills" / "siemens-ladder" / "templates" / "电机正反转.json"
        ).read_text(encoding="utf-8")
        lad_val = _extract_payload(
            await rt_session.call_tool(
                "plc_validate_ladder", {"ladder_spec_json": ladder_json}
            )
        )
        assert lad_val["valid"] is True
        assert lad_val["schema_valid"] is True
        assert lad_val["safety_valid"] is True

        xml_res = _extract_payload(
            await tia_session.call_tool(
                "tia_ladder_generate_xml", {"ladderSpecJson": ladder_json}
            )
        )
        assert xml_res["blockName"] == "MotorForwardReverse"
        assert int(xml_res["networkCount"]) >= 1
        xml_text = str(xml_res["simaticMlXml"])
        assert "V21" in xml_text
        xml_root = ET.fromstring(xml_text)
        assert xml_root.tag == "Document"

        # 4. 运行态安全写链：ESTOP 拒绝 → 超限拒绝 → 合法值预览拦截 → 带令牌写入成功 → HMAC 审计完好
        estop_res = _extract_payload(
            await rt_session.call_tool(
                "plc_write_tags_safe",
                {
                    "protocol": "s7",
                    "address": "DB1.ESTOP",
                    "value": True,
                    "operator": "e2e-op",
                },
            )
        )
        assert estop_res["allowed"] is False
        assert "禁止写入安全标签" in str(estop_res["reason"])

        over_res = _extract_payload(
            await rt_session.call_tool(
                "plc_write_tags_safe",
                {
                    "protocol": "s7",
                    "address": "MW14",
                    "value": 9999,
                    "operator": "e2e-op",
                },
            )
        )
        assert over_res["allowed"] is False
        assert "超出最大值限制" in str(over_res["reason"])

        preview_res = _extract_payload(
            await rt_session.call_tool(
                "plc_write_tags_safe",
                {
                    "protocol": "s7",
                    "address": "MW14",
                    "value": 1200,
                    "operator": "e2e-op",
                },
            )
        )
        assert preview_res["allowed"] is False
        assert preview_res["needs_confirmation"] is True

        confirm_svc = ConfirmationService(
            secret=confirm_secret,
            store_path=confirm_store,
        )
        try:
            token = confirm_svc.issue(
                operator="e2e-op",
                approver="e2e-approver",
                target="DB1.MotorSpeed",
                value=1200,
                device_id="s7:192.168.0.1:0:1",
                audit_id="e2e-approval-1",
            )
        finally:
            confirm_svc.close()

        write_ok = _extract_payload(
            await rt_session.call_tool(
                "plc_write_tags_safe",
                {
                    "protocol": "s7",
                    "address": "MW14",
                    "value": 1200,
                    "operator": "e2e-op",
                    "confirmation_token": token,
                },
            )
        )
        assert write_ok["allowed"] is True
        assert write_ok["readback_value"] == 1200
        assert write_ok["audit_id"]

        read_back = _extract_payload(
            await rt_session.call_tool(
                "plc_read_tags", {"protocol": "s7", "addresses": ["MW14"]}
            )
        )
        assert read_back["ok"] is True
        assert read_back["results"][0]["value"] == 1200

        safety_status = _extract_payload(
            await rt_session.call_tool("plc_safety_status", {})
        )
        assert safety_status["rules_loaded"] is True
        assert safety_status["audit_chain_valid"] is True
        assert safety_status["fuse"]["tripped"] is False
        assert safety_status["fuse"]["consecutive_errors"] == 0
        assert int(safety_status["recent_audit_count"]) >= 4

    # 离线双重验证落盘 HMAC 审计链完整有效
    disk_audit = AuditLogger(audit_log_path, hmac_key=audit_key)
    assert disk_audit.verify() is True
