"""跨文件文档（README / README_EN / AGENTS）、契约与零硬编码绝对路径防漂移测试。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

from plc_runtime_mcp.config import find_repo_root

# 已废弃的 v1 历史工具名（不得再出现在主文档或契约中）
_DEPRECATED_LEGACY_TOOLS: frozenset[str] = frozenset(
    {
        "tia_open_project",
        "tia_create_fb",
        "tia_import_scl",
        "tia_export_block",
        "tia_connect",
        "tia_download_plc",
        "s7_write_tag",
        "s7_read_tag",
        "opcua_write_node",
        "modbus_write_coil",
        "plc_set_run_mode",
        "plc_emergency_override",
        "plc_write_raw_s7",
    }
)

# 文档中合法出现、但属于包名/配置而非 MCP 工具名的 tia_*/plc_* 标识符
_NON_TOOL_IDENTIFIERS: frozenset[str] = frozenset({"plc_runtime_mcp"})


def _load_contract_tools(repo_root: Path) -> set[str]:
    raw: Any = json.loads(
        (repo_root / "contracts" / "tool_annotations.json").read_text(encoding="utf-8")
    )
    servers = cast(dict[str, Any], raw)["servers"]
    tia_tools = set(cast(dict[str, Any], servers["tia-mcp"]["tools"]).keys())
    rt_tools = set(cast(dict[str, Any], servers["runtime-mcp"]["tools"]).keys())
    return tia_tools | rt_tools


def test_all_contract_tools_and_flags_synced_across_docs() -> None:
    repo = find_repo_root()
    contract_tools = _load_contract_tools(repo)
    assert "tia_snapshot_list" in contract_tools
    assert len(contract_tools) == 19

    doc_names = ("README.md", "README_EN.md", "AGENTS.md")
    for doc_name in doc_names:
        text = (repo / doc_name).read_text(encoding="utf-8")

        # 1. contracts/tool_annotations.json 中所有工具名均必须在文档中出现
        for tool_name in sorted(contract_tools):
            assert tool_name in text, f"{doc_name} 缺少工具声明: {tool_name}"

        # 2. 不得残留已废弃旧工具名
        for legacy in _DEPRECATED_LEGACY_TOOLS:
            assert legacy not in text, f"{doc_name} 残留已废弃旧工具名: {legacy}"

        # 3. 反向防漂移：反引号中引用的所有 tia_*/plc_* 工具名必须真实存在于契约中
        backticked = set(re.findall(r"`((?:tia|plc)_[a-z0-9_]+)`", text))
        unknown_tools = backticked - contract_tools - _NON_TOOL_IDENTIFIERS
        assert unknown_tools == set(), (
            f"{doc_name} 引用了未在 contracts/tool_annotations.json 注册的工具: {unknown_tools}"
        )

        # 4. 关键 CLI 启动参数与诊断命令已同步写入文档
        assert "--fake-session" in text, f"{doc_name} 缺少 --fake-session 说明"
        assert "--allow-headless" in text, f"{doc_name} 缺少 --allow-headless 说明"
        assert "plc-runtime-mcp --doctor" in text, (
            f"{doc_name} 缺少 plc-runtime-mcp --doctor 说明"
        )


def test_no_hardcoded_d_drive_paths_in_source_or_config() -> None:
    repo = find_repo_root()
    scan_roots = (
        repo / "runtime-mcp" / "src",
        repo / "tia-mcp" / "src",
        repo / "config",
        repo / "contracts",
        repo / ".github",
    )
    scan_files = [
        repo / ".env.example",
        repo / ".mcp.json",
        repo / ".mcp.json.example",
        repo / "Makefile",
        repo / "AGENTS.md",
        repo / "CLAUDE.md",
    ]
    for folder in scan_roots:
        for item in folder.rglob("*"):
            if not item.is_file():
                continue
            rel = item.relative_to(repo).as_posix()
            if any(
                seg in rel
                for seg in (
                    "/bin/",
                    "/obj/",
                    "/.venv/",
                    "__pycache__",
                    ".pytest_cache",
                    ".ruff_cache",
                )
            ):
                continue
            scan_files.append(item)

    # 匹配实际文件路径形式 D:\foo 或 D:/foo（排除禁止说明里的 `D:\` 或注释说明）
    hardcoded_path_re = re.compile(r"(?i)\bD:(?:\\|/)[^\s`\"'\)<>]+")
    violations: list[str] = []

    for file_path in scan_files:
        if not file_path.exists():
            continue
        try:
            content = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(content.splitlines(), 1):
            stripped = line.strip()
            # 排除注释行
            if stripped.startswith(("#", "//", "<!--", "*")):
                continue
            if hardcoded_path_re.search(line):
                violations.append(f"{file_path.relative_to(repo)}:{lineno}: {stripped}")

    assert violations == [], "检测到硬编码 D:\\ 绝对路径:\n" + "\n".join(violations)
