"""风险等级定义（L0-L4），与 contracts/risk_levels.yaml 对齐。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class RiskLevel(StrEnum):
    """工业操作风险等级 L0-L4。"""

    L0_READ_ONLY = "L0"
    L1_OFFLINE_VERIFY = "L1"
    L2_TIA_EDIT = "L2"
    L3_SIM_CONTROL = "L3"
    L4_REAL_DEVICE = "L4"


@dataclass(frozen=True)
class RiskPolicy:
    description: str
    default_registered: bool
    requires_write_gate: bool
    requires_backup: bool
    requires_confirmation: bool
    default_disabled: bool = False


RISK_POLICIES: dict[RiskLevel, RiskPolicy] = {
    RiskLevel.L0_READ_ONLY: RiskPolicy(
        description="纯读取与探测，无需人工确认",
        default_registered=True,
        requires_write_gate=False,
        requires_backup=False,
        requires_confirmation=False,
    ),
    RiskLevel.L1_OFFLINE_VERIFY: RiskPolicy(
        description="离线静态检查与本地 XML 生成，不修改项目与 PLC",
        default_registered=True,
        requires_write_gate=False,
        requires_backup=False,
        requires_confirmation=False,
    ),
    RiskLevel.L2_TIA_EDIT: RiskPolicy(
        description="TIA 工程态修改，需 --allow-write、快照与编译失败自动回滚",
        default_registered=False,
        requires_write_gate=True,
        requires_backup=True,
        requires_confirmation=False,
    ),
    RiskLevel.L3_SIM_CONTROL: RiskPolicy(
        description="隔离仿真运行态写入与 PLCSIM 控制，需 PLC_ALLOW_WRITE=true 与安全护栏",
        default_registered=False,
        requires_write_gate=True,
        requires_backup=True,
        requires_confirmation=True,
    ),
    RiskLevel.L4_REAL_DEVICE: RiskPolicy(
        description="真实产线 PLC 写入，默认硬禁用",
        default_registered=False,
        requires_write_gate=True,
        requires_backup=True,
        requires_confirmation=True,
        default_disabled=True,
    ),
}


def is_default_disabled(level: RiskLevel) -> bool:
    return RISK_POLICIES[level].default_disabled


def requires_confirmation(level: RiskLevel) -> bool:
    return RISK_POLICIES[level].requires_confirmation


def requires_backup(level: RiskLevel) -> bool:
    return RISK_POLICIES[level].requires_backup
