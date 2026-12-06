"""LadderSpec JSON Schema、语义安全（急停/过载/正反转互锁/防双线圈）与 LAD AST 测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from plc_runtime_mcp.linters import (
    LadderBlock,
    safety_validate_ladder,
    validate_ladder_spec,
)


def _valid_motor_spec() -> dict[str, Any]:
    return {
        "blockName": "MotorFwdRev",
        "blockNumber": 101,
        "description": "带急停/过载/互锁的电机正反转",
        "interface": {
            "inputs": [
                {"name": "iStartFwd", "type": "Bool", "comment": "正转启动", "address": "%I0.0"},
                {"name": "iStartRev", "type": "Bool", "comment": "反转启动", "address": "%I0.1"},
                {"name": "iStop", "type": "Bool", "comment": "急停", "address": "%I0.2"},
                {"name": "iOverload", "type": "Bool", "comment": "过载", "address": "%I0.3"},
            ],
            "outputs": [
                {"name": "oMotorFwd", "type": "Bool", "comment": "正转输出", "address": "%Q0.0"},
                {"name": "oMotorRev", "type": "Bool", "comment": "反转输出", "address": "%Q0.1"},
            ],
            "local": [],
        },
        "networks": [
            {
                "title": "正转控制",
                "comment": "",
                "elements": [
                    {"type": "normally_open", "operand": "iStartFwd"},
                    {"type": "normally_closed", "operand": "iStop"},
                    {"type": "normally_closed", "operand": "iOverload"},
                    {"type": "normally_closed", "operand": "oMotorRev"},
                    {"type": "coil", "operand": "oMotorFwd"},
                ],
            },
            {
                "title": "反转控制",
                "comment": "",
                "elements": [
                    {"type": "normally_open", "operand": "iStartRev"},
                    {"type": "normally_closed", "operand": "iStop"},
                    {"type": "normally_closed", "operand": "iOverload"},
                    {"type": "normally_closed", "operand": "oMotorFwd"},
                    {"type": "coil", "operand": "oMotorRev"},
                ],
            },
        ],
    }


def test_valid_ladder_spec_and_ast_roundtrip(repo_root: Path) -> None:
    spec = _valid_motor_spec()
    res = validate_ladder_spec(
        spec, schema_path=repo_root / "contracts" / "ladder_spec.schema.json"
    )
    assert res["valid"] is True
    assert res["schema_errors"] == []
    assert res["safety_warnings"] == []

    block = LadderBlock.from_dict(spec)
    assert block.name == "MotorFwdRev"
    assert len(block.networks) == 2
    assert block.to_dict()["blockName"] == "MotorFwdRev"


def test_missing_estop_overload_and_reverse_interlock_rejected() -> None:
    spec = _valid_motor_spec()
    # 移除网络 1 中的 iStop、iOverload 与 oMotorRev 互锁
    spec["networks"][0]["elements"] = [
        {"type": "normally_open", "operand": "iStartFwd"},
        {"type": "coil", "operand": "oMotorFwd"},
    ]
    res = safety_validate_ladder(spec)
    assert res["safe"] is False
    joined = "\n".join(res["warnings"])
    assert "急停互锁" in joined
    assert "过载互锁" in joined
    assert "反转输出互锁" in joined


def test_double_coil_detected() -> None:
    spec = _valid_motor_spec()
    spec["networks"].append(
        {
            "title": "重复驱动正转线圈",
            "comment": "",
            "elements": [
                {"type": "normally_open", "operand": "iStartFwd"},
                {"type": "normally_closed", "operand": "iStop"},
                {"type": "normally_closed", "operand": "iOverload"},
                {"type": "normally_closed", "operand": "oMotorRev"},
                {"type": "coil", "operand": "oMotorFwd"},
            ],
        }
    )
    res = safety_validate_ladder(spec)
    assert res["safe"] is False
    assert any("双线圈" in w for w in res["warnings"])


def test_path_traversal_block_name_rejected_by_schema(repo_root: Path) -> None:
    spec = _valid_motor_spec()
    spec["blockName"] = "../../evil"
    res = validate_ladder_spec(
        spec, schema_path=repo_root / "contracts" / "ladder_spec.schema.json"
    )
    assert res["valid"] is False
    assert res["schema_valid"] is False
