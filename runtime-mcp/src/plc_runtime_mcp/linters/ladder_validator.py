"""LadderSpec JSON Schema 校验 + 梯形图语义安全校验（防双线圈 / 急停 / 过载 / 正反转互锁）。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

import jsonschema

from plc_runtime_mcp.config import find_repo_root

_SUPPORTED_TYPES: frozenset[str] = frozenset({"Bool", "Int", "Real", "Word"})
_BOOLEAN_ELEMENTS: frozenset[str] = frozenset(
    {"normally_open", "normally_closed", "coil", "coil_set", "coil_reset"}
)
_TIMER_ELEMENTS: frozenset[str] = frozenset({"timer_on_delay", "timer_off_delay"})
_OUTPUT_COILS: frozenset[str] = frozenset({"coil", "coil_set", "coil_reset"})
_TIME_PATTERN = re.compile(r"^(?:T#|TIME#)(?:\d+(?:MS|US|NS|D|H|M|S))+$")

_SCHEMA_CACHE: dict[Path, dict[str, Any]] = {}


def _load_schema(schema_path: Path | None = None) -> dict[str, Any]:
    path = (
        schema_path or (find_repo_root() / "contracts" / "ladder_spec.schema.json")
    ).resolve()
    cached = _SCHEMA_CACHE.get(path)
    if cached is not None:
        return cached
    loaded: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"LadderSpec Schema 格式无效: {path}")
    typed_schema = {str(k): v for k, v in cast(dict[str, Any], loaded).items()}
    _SCHEMA_CACHE[path] = typed_schema
    return typed_schema


def validate_ladder_schema(
    spec: dict[str, Any], *, schema_path: Path | None = None
) -> dict[str, Any]:
    """按 contracts/ladder_spec.schema.json 校验 LadderSpec 结构。"""
    schema = _load_schema(schema_path)
    validator: Any = jsonschema.Draft7Validator(schema)
    errors: list[str] = []
    for err in validator.iter_errors(spec):
        path_str = " → ".join(str(p) for p in err.absolute_path) or "(根)"
        errors.append(f"{path_str}: {err.message}")
    if errors:
        return {"valid": False, "errors": errors}
    return {"valid": True, "errors": []}


def _is_estop(name: str) -> bool:
    lowered = name.casefold()
    return "stop" in lowered or "emergency" in lowered


def _is_overload(name: str) -> bool:
    lowered = name.casefold()
    return "overload" in lowered or "fault" in lowered


def _is_forward(name: str) -> bool:
    lowered = name.casefold()
    return "fwd" in lowered or "forward" in lowered


def _is_reverse(name: str) -> bool:
    lowered = name.casefold()
    return "rev" in lowered or "reverse" in lowered


def _is_motor_output(name: str) -> bool:
    lowered = name.casefold()
    return any(
        kw in lowered
        for kw in ("motor", "run", "fwd", "forward", "rev", "reverse", "pump", "conveyor")
    )


def safety_validate_ladder(spec: dict[str, Any]) -> dict[str, Any]:
    """执行梯形图语义安全校验：急停/过载/正反转互锁 + 双线圈检测 + 变量类型一致性。"""
    warnings: list[str] = []
    raw_interface: Any = spec.get("interface")
    raw_networks: Any = spec.get("networks")
    if (
        not isinstance(raw_interface, dict)
        or not isinstance(raw_networks, list)
        or not raw_networks
    ):
        return {"safe": False, "warnings": ["缺少有效的 interface 或 networks"]}

    interface = cast(dict[str, Any], raw_interface)
    networks = cast(list[Any], raw_networks)

    variables: dict[str, dict[str, Any]] = {}
    outputs: set[str] = set()
    for section in ("inputs", "outputs", "local"):
        entries_obj: Any = interface.get(section, [])
        if not isinstance(entries_obj, list):
            warnings.append(f"interface.{section} 必须是数组")
            continue
        for idx, var_obj in enumerate(cast(list[Any], entries_obj)):
            if not isinstance(var_obj, dict):
                warnings.append(f"interface.{section}[{idx}] 不是对象")
                continue
            variable = cast(dict[str, Any], var_obj)
            name: Any = variable.get("name")
            value_type: Any = variable.get("type")
            if not isinstance(name, str) or not name:
                warnings.append(f"interface.{section}[{idx}] 缺少变量名")
                continue
            key = name.casefold()
            if key in variables:
                warnings.append(f"变量名重复: {name}")
                continue
            if value_type not in _SUPPORTED_TYPES:
                warnings.append(f"变量 {name} 使用不支持的类型: {value_type}")
            if section in {"inputs", "outputs"} and not variable.get("address"):
                warnings.append(f"I/O 变量 {name} 缺少物理地址映射")
            variables[key] = {str(k): v for k, v in variable.items()}
            if section == "outputs":
                outputs.add(key)

    motor_outputs = {name for name in outputs if _is_motor_output(name)}
    forward_outputs = {name for name in motor_outputs if _is_forward(name)}
    reverse_outputs = {name for name in motor_outputs if _is_reverse(name)}
    timer_instances: set[str] = set()
    plain_coil_networks: dict[str, list[int]] = {}

    for net_idx, net_obj in enumerate(networks):
        if not isinstance(net_obj, dict):
            warnings.append(f"networks[{net_idx}] 不是对象")
            continue
        network = cast(dict[str, Any], net_obj)
        elements_obj: Any = network.get("elements")
        if not isinstance(elements_obj, list) or not elements_obj:
            warnings.append(f"networks[{net_idx}] 缺少元素")
            continue

        normally_closed: set[str] = set()
        driven_motor_outputs: set[str] = set()

        for elem_idx, elem_obj in enumerate(cast(list[Any], elements_obj)):
            if not isinstance(elem_obj, dict):
                warnings.append(f"networks[{net_idx}].elements[{elem_idx}] 不是对象")
                continue
            element = cast(dict[str, Any], elem_obj)
            elem_type: Any = element.get("type")
            operand: Any = element.get("operand")
            prefix = f"networks[{net_idx}].elements[{elem_idx}]"

            if elem_type in _TIMER_ELEMENTS:
                timer_instance: Any = element.get("timer_instance")
                preset_time: Any = element.get("preset_time")
                if not isinstance(timer_instance, str) or not timer_instance:
                    warnings.append(f"{prefix} 缺少 timer_instance")
                elif timer_instance.casefold() in timer_instances:
                    warnings.append(f"定时器实例重复: {timer_instance}")
                else:
                    timer_instances.add(timer_instance.casefold())
                if not isinstance(preset_time, str) or not _TIME_PATTERN.fullmatch(
                    preset_time
                ):
                    warnings.append(f"{prefix} 的 preset_time 无效")
                if operand:
                    warnings.append(f"{prefix} 的定时器不得携带会被忽略的 operand")
                continue

            if elem_type not in _BOOLEAN_ELEMENTS:
                warnings.append(f"{prefix} 使用不支持的元素类型: {elem_type}")
                continue
            if not isinstance(operand, str) or not operand:
                warnings.append(f"{prefix} 缺少 operand")
                continue
            operand_key = operand.casefold()
            var = variables.get(operand_key)
            if var is None:
                warnings.append(f"{prefix} 引用未声明变量: {operand}")
                continue
            if var.get("type") != "Bool":
                warnings.append(f"{prefix} 的布尔元件引用了非 Bool 变量: {operand}")
            if elem_type == "normally_closed":
                normally_closed.add(operand_key)
            if elem_type == "coil":
                plain_coil_networks.setdefault(operand_key, []).append(net_idx + 1)
            if elem_type in _OUTPUT_COILS and operand_key in motor_outputs:
                driven_motor_outputs.add(operand_key)

        for output_key in driven_motor_outputs:
            output_name = str(variables[output_key]["name"])
            if not any(_is_estop(name) for name in normally_closed):
                warnings.append(
                    f"网络 {net_idx + 1} 驱动 {output_name} 时缺少常闭急停互锁 iStop"
                )
            if not any(_is_overload(name) for name in normally_closed):
                warnings.append(
                    f"网络 {net_idx + 1} 驱动 {output_name} 时缺少常闭过载互锁 iOverload"
                )
            if (
                output_key in forward_outputs
                and reverse_outputs
                and not (normally_closed & reverse_outputs)
            ):
                warnings.append(
                    f"网络 {net_idx + 1} 驱动 {output_name} 时缺少反转输出互锁"
                )
            if (
                output_key in reverse_outputs
                and forward_outputs
                and not (normally_closed & forward_outputs)
            ):
                warnings.append(
                    f"网络 {net_idx + 1} 驱动 {output_name} 时缺少正转输出互锁"
                )

    for var_key, net_numbers in plain_coil_networks.items():
        if len(net_numbers) > 1:
            var_name = str(variables[var_key]["name"])
            warnings.append(
                f"检测到双线圈输出（Double Coil）: {var_name} "
                f"在网络 {net_numbers} 中重复被普通线圈驱动"
            )

    if warnings:
        return {"safe": False, "warnings": warnings}
    return {"safe": True, "warnings": []}


def validate_ladder_spec(
    spec: dict[str, Any], *, schema_path: Path | None = None
) -> dict[str, Any]:
    """联合执行 JSON Schema 校验与语义安全校验。"""
    schema_res = validate_ladder_schema(spec, schema_path=schema_path)
    safety_res = safety_validate_ladder(spec)
    valid = bool(schema_res["valid"]) and bool(safety_res["safe"])
    return {
        "valid": valid,
        "schema_valid": bool(schema_res["valid"]),
        "safety_valid": bool(safety_res["safe"]),
        "schema_errors": list(schema_res["errors"]),
        "safety_warnings": list(safety_res["warnings"]),
    }
