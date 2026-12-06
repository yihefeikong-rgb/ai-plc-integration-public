"""强类型运行时配置与唯一受控目标绑定（零本机绝对路径硬编码）。"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, cast
from urllib.parse import urlparse

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_logger = logging.getLogger(__name__)

APPROVED_PROFILE = "isolated_plcsim_v21"
APPROVED_TIA_VERSION = "V21"
APPROVED_PROJECT_NAME = "demo_V21.ap21"
APPROVED_PLCSIM_INSTANCE = "factoryio"
APPROVED_DEVICE_NAME = "S7-1500/ET200MP station_1"
APPROVED_PLC_IP = "192.168.0.1"
OPCUA_PORT = 4840


class TargetConfigurationError(RuntimeError):
    """唯一控制目标与 V21/隔离 PLCSIM 契约不一致（fail-closed）。"""


def find_repo_root(start: Path | None = None) -> Path:
    """定位仓库根目录（含 contracts/ 与 config/）。"""
    candidate = (start or Path(__file__)).resolve()
    for parent in (candidate, *candidate.parents):
        if (parent / "contracts").is_dir() and (parent / "config").is_dir():
            return parent
    return Path(__file__).resolve().parents[3]


def parse_max_consecutive_errors(raw_value: object) -> int:
    """解析最大连续异常阈值；非法值 fail-closed 回退为 1（最严格）。"""
    if isinstance(raw_value, bool):
        _logger.error(
            "无效的 SAFETY_MAX_CONSECUTIVE_ERRORS=%r（不允许 bool），fail-closed 回退为 1",
            raw_value,
        )
        return 1
    try:
        value = int(str(raw_value).strip())
    except (ValueError, TypeError):
        _logger.error(
            "无效的 SAFETY_MAX_CONSECUTIVE_ERRORS=%r，fail-closed 回退为 1",
            raw_value,
        )
        return 1
    if value < 1:
        _logger.error(
            "SAFETY_MAX_CONSECUTIVE_ERRORS=%d 必须为正整数，fail-closed 回退为 1",
            value,
        )
        return 1
    return value


def parse_bool_flag(raw_value: str | bool | None, *, default: bool = False) -> bool:
    """严格解析布尔环境变量。"""
    if isinstance(raw_value, bool):
        return raw_value
    if raw_value is None:
        return default
    return raw_value.strip().lower() in {"true", "1", "yes", "on"}


@dataclass(frozen=True)
class SafetyBitAddressConfig:
    """符号安全位到 S7 物理地址 / OPC UA NodeId 的映射条目。"""

    symbol: str
    s7: str | None = None
    opcua: str | None = None
    default: str | None = None

    def resolve(self, protocol: str | None = None) -> str | None:
        proto = (protocol or "").strip().lower()
        if proto == "s7":
            if self.s7:
                return self.s7
            if self.default and not self.default.lower().startswith("ns="):
                return self.default
            return None
        if proto == "opcua":
            if self.opcua:
                return self.opcua
            if self.default and self.default.lower().startswith(
                ("ns=", "i=", "s=", "g=", "b=")
            ):
                return self.default
            return None
        return self.default or self.s7 or self.opcua


def parse_safety_bit_addresses(raw_obj: object) -> dict[str, SafetyBitAddressConfig]:
    """校验并解析 safety_bit_addresses 映射；格式非法时抛 ValueError（fail-closed）。"""
    if raw_obj is None:
        return {}
    if isinstance(raw_obj, str):
        stripped = raw_obj.strip()
        if not stripped:
            return {}
        loaded: Any = json.loads(stripped)
    else:
        loaded = raw_obj

    if not isinstance(loaded, dict):
        raise ValueError("safety_bit_addresses 必须是映射对象")

    raw_map = cast(dict[Any, Any], loaded)
    parsed: dict[str, SafetyBitAddressConfig] = {}
    for raw_symbol, entry_obj in raw_map.items():
        if not isinstance(raw_symbol, str) or not raw_symbol.strip():
            raise ValueError(f"safety_bit_addresses 包含无效符号名: {raw_symbol!r}")
        symbol = raw_symbol.strip()
        if isinstance(entry_obj, str):
            addr = entry_obj.strip()
            if not addr:
                raise ValueError(f"safety_bit_addresses 地址不能为空: {symbol!r}")
            parsed[symbol.upper()] = SafetyBitAddressConfig(symbol=symbol, default=addr)
            continue

        if not isinstance(entry_obj, dict):
            raise ValueError(f"safety_bit_addresses 条目格式无效: {symbol!r}")

        entry = cast(dict[Any, Any], entry_obj)
        s7_val = entry.get("s7")
        opcua_val = entry.get("opcua")
        default_val = entry.get("address") or entry.get("node_id")

        s7_addr = s7_val.strip() if isinstance(s7_val, str) and s7_val.strip() else None
        opcua_addr = (
            opcua_val.strip() if isinstance(opcua_val, str) and opcua_val.strip() else None
        )
        def_addr = (
            default_val.strip()
            if isinstance(default_val, str) and default_val.strip()
            else None
        )

        if s7_val is not None and s7_addr is None:
            raise ValueError(f"safety_bit_addresses[{symbol!r}].s7 必须为非空字符串")
        if opcua_val is not None and opcua_addr is None:
            raise ValueError(f"safety_bit_addresses[{symbol!r}].opcua 必须为非空字符串")
        if s7_addr is None and opcua_addr is None and def_addr is None:
            raise ValueError(
                f"safety_bit_addresses[{symbol!r}] 至少需要配置 s7 / opcua / address 之一"
            )

        parsed[symbol.upper()] = SafetyBitAddressConfig(
            symbol=symbol,
            s7=s7_addr,
            opcua=opcua_addr,
            default=def_addr,
        )
    return parsed


@dataclass(frozen=True)
class ControlTarget:
    """已通过契约校验的受控 PLC 目标身份。"""

    profile: str
    tia_version: str
    project_path: PureWindowsPath
    plcsim_instance: str
    plc_ip: str
    device_name: str


class RuntimeSettings(BaseSettings):
    """runtime-mcp 强类型环境配置（Pydantic Settings）。"""

    model_config = SettingsConfigDict(
        env_prefix="",
        case_sensitive=False,
        extra="ignore",
    )

    # 写闸门：支持 PLC_ALLOW_WRITE 或 RUNTIME_ALLOW_WRITE（默认 False 只读）
    plc_allow_write: str = Field(default="false", alias="PLC_ALLOW_WRITE")
    runtime_allow_write: str = Field(default="false", alias="RUNTIME_ALLOW_WRITE")
    allow_real_device: bool = Field(default=False, alias="PLC_ALLOW_REAL_DEVICE")

    # 受控目标绑定（纯环境变量驱动，不写死任何 D:\ 本机路径）
    target_profile: str = Field(default=APPROVED_PROFILE, alias="PLC_TARGET_PROFILE")
    tia_version: str = Field(default=APPROVED_TIA_VERSION, alias="TIA_VERSION")
    tia_project_path: str = Field(default=APPROVED_PROJECT_NAME, alias="TIA_PROJECT_PATH")
    plcsim_instance: str = Field(default=APPROVED_PLCSIM_INSTANCE, alias="PLCSIM_INSTANCE")
    plc_ip: str = Field(default=APPROVED_PLC_IP, alias="PLCSIM_TARGET_IP")
    device_name: str = Field(default=APPROVED_DEVICE_NAME, alias="TIA_DEVICE_NAME")

    # 安全策略配置（字符串接收以便非法配置显式 fail-closed 回退为 1）
    safety_max_consecutive_errors: str = Field(
        default="3", alias="SAFETY_MAX_CONSECUTIVE_ERRORS"
    )
    safety_write_confirm: str = Field(default="true", alias="SAFETY_WRITE_CONFIRM")
    interlock_rules_path: str = Field(default="", alias="INTERLOCK_RULES_PATH")
    safety_bit_addresses: str = Field(default="", alias="SAFETY_BIT_ADDRESSES")
    audit_log_path: str = Field(default="", alias="AUDIT_LOG_PATH")
    fuse_state_path: str = Field(default="", alias="FUSE_STATE_PATH")
    audit_hmac_key: str = Field(default="", alias="AUDIT_HMAC_KEY")
    confirmation_secret: str = Field(default="", alias="SAFETY_CONFIRMATION_SECRET")
    confirmation_store_path: str = Field(default="", alias="SAFETY_CONFIRMATION_STORE")
    mcp_auth_token: str = Field(default="", alias="MCP_AUTH_TOKEN")

    # 协议参数
    s7_rack: int = Field(default=0, alias="S7_RACK")
    s7_slot: int = Field(default=1, alias="S7_SLOT")
    opcua_port: int = Field(default=OPCUA_PORT, alias="OPCUA_PORT")
    opcua_security_string: str = Field(default="", alias="OPCUA_SECURITY_STRING")
    modbus_host: str = Field(default="127.0.0.1", alias="MODBUS_HOST")
    modbus_port: int = Field(default=502, alias="MODBUS_PORT")
    melsec_host: str = Field(default="127.0.0.1", alias="MELSEC_HOST")
    melsec_port: int = Field(default=5000, alias="MELSEC_PORT")
    melsec_series: str = Field(default="FX", alias="MELSEC_SERIES")

    # 仿真模式：默认使用内置离线仿真器（"simulator"），真实仿真需显式设为 "live"
    driver_mode: str = Field(default="simulator", alias="PLC_DRIVER_MODE")
    plcsim_adv_dir: str = Field(default="", alias="PLCSIM_ADV_DIR")
    golden_zip_path: str = Field(default="", alias="GOLDEN_ZIP_PATH")
    golden_storage_path: str = Field(default="", alias="GOLDEN_STORAGE_PATH")
    factory_io_dir: str = Field(default="", alias="FACTORY_IO_DIR")

    @property
    def write_enabled(self) -> bool:
        """任一写闸门环境变量显式开启时启用 L3 仿真写入工具。"""
        return parse_bool_flag(self.plc_allow_write) or parse_bool_flag(self.runtime_allow_write)

    @property
    def max_consecutive_errors(self) -> int:
        return parse_max_consecutive_errors(self.safety_max_consecutive_errors)

    @property
    def write_confirm_enabled(self) -> bool:
        return parse_bool_flag(self.safety_write_confirm, default=True)

    def resolved_interlock_rules_path(self) -> Path:
        if self.interlock_rules_path:
            return Path(self.interlock_rules_path)
        return find_repo_root() / "config" / "interlock-rules.yml"

    def resolved_audit_log_path(self) -> Path:
        if self.audit_log_path:
            return Path(self.audit_log_path)
        return find_repo_root() / "logs" / "audit.log"

    def resolved_fuse_state_path(self) -> Path:
        if self.fuse_state_path:
            return Path(self.fuse_state_path)
        return find_repo_root() / "logs" / "fuse_state.json"

    def resolved_ladder_schema_path(self) -> Path:
        return find_repo_root() / "contracts" / "ladder_spec.schema.json"

    def parsed_safety_bit_addresses(self) -> dict[str, SafetyBitAddressConfig]:
        if not self.safety_bit_addresses.strip():
            return {}
        return parse_safety_bit_addresses(self.safety_bit_addresses)


def validate_control_target(settings: RuntimeSettings | None = None) -> ControlTarget:
    """验证唯一受控目标契约；任何漂移立即 fail-closed 抛 TargetConfigurationError。"""
    cfg = settings or RuntimeSettings()
    profile = cfg.target_profile.strip()
    tia_version = cfg.tia_version.strip().upper()
    raw_project = cfg.tia_project_path.strip() or APPROVED_PROJECT_NAME
    project_path = PureWindowsPath(raw_project)
    plcsim_instance = cfg.plcsim_instance.strip()
    plc_ip = cfg.plc_ip.strip()
    device_name = cfg.device_name.strip()

    errors: list[str] = []
    if profile != APPROVED_PROFILE:
        errors.append(f"target.profile 必须为 {APPROVED_PROFILE}，收到 {profile!r}")
    if tia_version != APPROVED_TIA_VERSION:
        errors.append(f"target.tia_version 必须为 {APPROVED_TIA_VERSION}，收到 {tia_version!r}")
    if project_path.name != APPROVED_PROJECT_NAME or project_path.suffix.lower() != ".ap21":
        errors.append(f"target.project_path 必须指向 {APPROVED_PROJECT_NAME}，收到 {raw_project!r}")
    if plcsim_instance != APPROVED_PLCSIM_INSTANCE:
        errors.append(
            f"target.plcsim_instance 必须为 {APPROVED_PLCSIM_INSTANCE}，收到 {plcsim_instance!r}"
        )
    if device_name != APPROVED_DEVICE_NAME:
        errors.append(
            f"target.device_name 必须为 {APPROVED_DEVICE_NAME}，收到 {device_name!r}"
        )
    try:
        ipaddress.ip_address(plc_ip)
    except ValueError:
        errors.append(f"target.plc_ip 不是有效 IP 地址: {plc_ip!r}")
    else:
        if plc_ip != APPROVED_PLC_IP:
            errors.append(
                f"target.plc_ip 必须为隔离 PLCSIM 地址 {APPROVED_PLC_IP}，收到 {plc_ip!r}"
            )

    if errors:
        raise TargetConfigurationError("; ".join(errors))

    return ControlTarget(
        profile=profile,
        tia_version=tia_version,
        project_path=project_path,
        plcsim_instance=plcsim_instance,
        plc_ip=plc_ip,
        device_name=device_name,
    )


def require_control_ip(
    ip: str,
    *,
    target: ControlTarget | None = None,
    settings: RuntimeSettings | None = None,
) -> ControlTarget:
    """拒绝任何偏离受控目标 IP 的 S7/PLCSIM 连接或写入。"""
    resolved = target or validate_control_target(settings)
    if ip.strip() != resolved.plc_ip:
        raise TargetConfigurationError(
            f"控制 IP 必须为唯一隔离目标 {resolved.plc_ip}，收到 {ip!r}"
        )
    return resolved


def require_plcsim_instance(
    instance_name: str,
    *,
    target: ControlTarget | None = None,
    settings: RuntimeSettings | None = None,
) -> ControlTarget:
    """拒绝操作受控白名单之外的 PLCSIM 实例。"""
    resolved = target or validate_control_target(settings)
    if instance_name.strip() != resolved.plcsim_instance:
        raise TargetConfigurationError(
            f"PLCSIM 实例必须为唯一隔离目标 {resolved.plcsim_instance}，收到 {instance_name!r}"
        )
    return resolved


def approved_opcua_endpoint(
    target: ControlTarget | None = None,
    settings: RuntimeSettings | None = None,
) -> str:
    resolved = target or validate_control_target(settings)
    return f"opc.tcp://{resolved.plc_ip}:{OPCUA_PORT}"


def redact_endpoint(endpoint: str) -> str:
    """脱敏端点：仅保留 scheme://host:port，不把凭据拼入错误消息。"""
    try:
        parsed = urlparse(endpoint)
        host = parsed.hostname or ""
        if parsed.port:
            host += f":{parsed.port}"
        return f"{parsed.scheme}://{host}" if parsed.scheme else "<redacted>"
    except ValueError:
        return "<redacted>"


def require_opcua_endpoint(
    endpoint: str,
    *,
    target: ControlTarget | None = None,
    settings: RuntimeSettings | None = None,
) -> ControlTarget:
    """仅允许连接唯一隔离目标的默认 OPC UA 端点，拒绝端点/端口/路径/凭据漂移。"""
    resolved = target or validate_control_target(settings)
    try:
        parsed = urlparse(endpoint)
        if (
            parsed.scheme != "opc.tcp"
            or parsed.hostname != resolved.plc_ip
            or parsed.port != OPCUA_PORT
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise TargetConfigurationError(
                f"OPC UA 端点必须为 {approved_opcua_endpoint(resolved)}，"
                f"收到 {redact_endpoint(endpoint)}"
            )
    except ValueError as exc:
        raise TargetConfigurationError(
            f"OPC UA 端点无效: {redact_endpoint(endpoint)}"
        ) from exc
    return resolved


def is_production_environment() -> bool:
    """判断当前是否显式声明为生产控制环境。"""
    prod_values = {"production", "prod"}
    return any(
        os.environ.get(name, "").strip().lower() in prod_values
        for name in ("AI_PLC_ENV", "CONTROL_ENV", "APP_ENV", "ENVIRONMENT")
    )
