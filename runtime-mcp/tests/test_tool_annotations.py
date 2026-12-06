"""锁定 runtime-mcp 所有工具的默认只读策略与 MCP Annotations 契约。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from plc_runtime_mcp.config import RuntimeSettings
from plc_runtime_mcp.server import create_server


def _load_runtime_contract(repo_root: Path) -> dict[str, Any]:
    raw: Any = json.loads(
        (repo_root / "contracts" / "tool_annotations.json").read_text(encoding="utf-8")
    )
    servers = cast(dict[str, Any], raw)["servers"]
    return cast(dict[str, Any], servers["runtime-mcp"]["tools"])


@pytest.mark.asyncio
async def test_default_startup_excludes_write_tools(
    isolated_settings: RuntimeSettings, repo_root: Path
) -> None:
    """默认启动（PLC_ALLOW_WRITE=false）下 tools/list 不得包含任何 L3 写入工具。"""
    server, _ = create_server(settings=isolated_settings)
    tools = await server.list_tools()
    tool_names = {t.name for t in tools}

    contract = _load_runtime_contract(repo_root)
    expected_default = {
        name
        for name, meta in contract.items()
        if bool(cast(dict[str, Any], meta)["default_registered"])
    }

    assert "plc_write_tags_safe" not in tool_names
    assert "plc_plcsim_control" not in tool_names
    assert tool_names == expected_default

    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


@pytest.mark.asyncio
async def test_write_gate_registers_destructive_tools_matching_contract(
    writable_settings: RuntimeSettings, repo_root: Path
) -> None:
    """开启 PLC_ALLOW_WRITE=true 后注册完整 9 个工具且注解与契约逐字锁定。"""
    server, _ = create_server(settings=writable_settings)
    tools = {t.name: t for t in await server.list_tools()}
    contract = _load_runtime_contract(repo_root)

    assert set(tools.keys()) == set(contract.keys())
    assert "plc_write_tags_safe" in tools
    assert "plc_plcsim_control" in tools

    for name, raw_meta in contract.items():
        meta = cast(dict[str, Any], raw_meta)
        expected_ann = cast(dict[str, bool], meta["annotations"])
        ann = tools[name].annotations
        assert ann is not None, f"工具 {name} 缺少 MCP ToolAnnotations"
        assert ann.read_only_hint is expected_ann["readOnlyHint"], name
        assert ann.destructive_hint is expected_ann["destructiveHint"], name
        assert ann.idempotent_hint is expected_ann["idempotentHint"], name
        assert ann.open_world_hint is expected_ann["openWorldHint"], name


@pytest.mark.asyncio
async def test_runtime_allow_write_alias_also_opens_gate(
    tmp_path: Path, repo_root: Path
) -> None:
    cfg = RuntimeSettings(
        PLC_ALLOW_WRITE="false",
        RUNTIME_ALLOW_WRITE="true",
        INTERLOCK_RULES_PATH=str(repo_root / "config" / "interlock-rules.yml"),
        AUDIT_LOG_PATH=str(tmp_path / "audit.log"),
        FUSE_STATE_PATH=str(tmp_path / "fuse.json"),
        AUDIT_HMAC_KEY="k",
    )
    server, _ = create_server(settings=cfg)
    names = {t.name for t in await server.list_tools()}
    assert {"plc_write_tags_safe", "plc_plcsim_control"}.issubset(names)
