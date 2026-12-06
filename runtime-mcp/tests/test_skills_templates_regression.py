"""skills/ 全量 SCL 与 LAD 模板自动化 CI 回归体检。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from plc_runtime_mcp.config import find_repo_root
from plc_runtime_mcp.linters import lint_scl, validate_ladder_spec

_REPO_ROOT = find_repo_root()
_SCL_FILES = sorted((_REPO_ROOT / "skills" / "siemens-scl" / "templates").glob("*.scl"))
_LAD_FILES = sorted((_REPO_ROOT / "skills" / "siemens-ladder" / "templates").glob("*.json"))


def test_template_inventory_is_not_empty() -> None:
    assert len(_SCL_FILES) >= 20, f"SCL 模板数量异常: {len(_SCL_FILES)}"
    assert len(_LAD_FILES) >= 21, f"LAD 模板数量异常: {len(_LAD_FILES)}"


@pytest.mark.parametrize("scl_path", _SCL_FILES, ids=lambda p: p.name)
def test_all_scl_templates_pass_lint_with_zero_issues(scl_path: Path) -> None:
    scl_code = scl_path.read_text(encoding="utf-8")
    issues = lint_scl(scl_code)
    assert issues == [], f"SCL 模板 {scl_path.name} 存在静态检查违规: {issues}"


@pytest.mark.parametrize("lad_path", _LAD_FILES, ids=lambda p: p.name)
def test_all_ladder_templates_pass_schema_and_semantic_safety(lad_path: Path) -> None:
    raw: Any = json.loads(lad_path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict), f"LAD 模板 {lad_path.name} 根节点必须是 JSON 对象"
    spec = {str(k): v for k, v in cast(dict[str, Any], raw).items()}

    result = validate_ladder_spec(
        spec,
        schema_path=_REPO_ROOT / "contracts" / "ladder_spec.schema.json",
    )
    assert result["schema_valid"] is True, (
        f"LAD 模板 {lad_path.name} Schema 校验失败: {result['schema_errors']}"
    )
    assert result["safety_valid"] is True, (
        f"LAD 模板 {lad_path.name} 语义安全校验失败: {result['safety_warnings']}"
    )
    assert result["valid"] is True
