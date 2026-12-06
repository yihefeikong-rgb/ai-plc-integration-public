"""plc-runtime-mcp --doctor 只读环境与安全状态诊断（零写副作用，不启动 stdio）。"""

from __future__ import annotations

import importlib.util
import json
import platform
from pathlib import Path
from typing import Any, cast

from plc_runtime_mcp.config import (
    RuntimeSettings,
    TargetConfigurationError,
    is_production_environment,
    validate_control_target,
)
from plc_runtime_mcp.safety.fuse import PersistentFuse
from plc_runtime_mcp.safety.hmac_audit import (
    AuditConfigurationError,
    AuditLogger,
    AuditStorageError,
)
from plc_runtime_mcp.safety.interlock import InterlockRuleStore


def _check_audit_chain_readonly(cfg: RuntimeSettings) -> dict[str, Any]:
    audit_path = cfg.resolved_audit_log_path()
    has_key = bool(cfg.audit_hmac_key.strip())
    exists = audit_path.exists()

    if not exists:
        if is_production_environment() and not has_key:
            return {
                "log_path": str(audit_path),
                "exists": False,
                "status": "missing_production_hmac_key",
                "valid": False,
                "ephemeral_key": True,
                "error": "生产环境缺少 AUDIT_HMAC_KEY，审计链路不可启用（fail-closed）",
            }
        return {
            "log_path": str(audit_path),
            "exists": False,
            "status": "not_initialized",
            "valid": True,
            "ephemeral_key": not has_key,
            "error": "",
        }

    try:
        logger = AuditLogger(audit_path, hmac_key=cfg.audit_hmac_key or None)
    except (AuditConfigurationError, AuditStorageError) as exc:
        return {
            "log_path": str(audit_path),
            "exists": True,
            "status": "error",
            "valid": False,
            "ephemeral_key": not has_key,
            "error": str(exc),
        }

    if not logger.ephemeral_key:
        try:
            chain_ok = logger.verify_chain()
        except AuditStorageError as exc:
            return {
                "log_path": str(audit_path),
                "exists": True,
                "status": "error",
                "valid": False,
                "ephemeral_key": False,
                "error": str(exc),
            }
        return {
            "log_path": str(audit_path),
            "exists": True,
            "status": "valid" if chain_ok else "tampered_or_corrupt",
            "valid": chain_ok,
            "ephemeral_key": False,
            "error": "" if chain_ok else "HMAC 审计哈希链校验失败（可能存在篡改或密钥不匹配）",
        }

    # 日志存在但未提供持久 AUDIT_HMAC_KEY：只读核查 JSON 与链结构连续性，避免用随机密钥误报
    try:
        raw_lines = [
            ln.strip()
            for ln in audit_path.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        if not raw_lines:
            return {
                "log_path": str(audit_path),
                "exists": True,
                "status": "tampered_or_corrupt",
                "valid": False,
                "ephemeral_key": True,
                "error": "审计日志文件为空白截断状态（fail-closed）",
            }
        expected_prev = "0" * 64
        for line in raw_lines:
            parsed: Any = json.loads(line)
            if not isinstance(parsed, dict):
                raise ValueError("审计条目不是 JSON 对象")
            typed = cast(dict[str, Any], parsed)
            if typed.get("prev_hash") != expected_prev:
                raise ValueError("prev_hash 链条断裂")
            entry_hash: Any = typed.get("hash")
            if not isinstance(entry_hash, str) or len(entry_hash) != 64:
                raise ValueError("hash 字段格式无效")
            expected_prev = entry_hash
    except Exception as exc:
        return {
            "log_path": str(audit_path),
            "exists": True,
            "status": "tampered_or_corrupt",
            "valid": False,
            "ephemeral_key": True,
            "error": f"审计日志结构损坏: {exc}",
        }

    return {
        "log_path": str(audit_path),
        "exists": True,
        "status": "unverified_no_hmac_key",
        "valid": True,
        "ephemeral_key": True,
        "error": "",
    }


def _check_fuse_readonly(cfg: RuntimeSettings) -> dict[str, Any]:
    fuse_path: Path = cfg.resolved_fuse_state_path()
    exists = fuse_path.exists()
    if not exists:
        return {
            "state_file": str(fuse_path),
            "exists": False,
            "tripped": False,
            "consecutive_errors": 0,
            "max_errors": cfg.max_consecutive_errors,
            "trip_reason": "",
        }
    fuse = PersistentFuse(
        fuse_path,
        max_errors=cfg.safety_max_consecutive_errors,
        audit_logger=None,
    )
    st = fuse.status()
    return {
        "state_file": str(fuse_path),
        "exists": True,
        "tripped": st.tripped,
        "consecutive_errors": st.consecutive_errors,
        "max_errors": st.max_errors,
        "trip_reason": st.trip_reason,
    }


def run_doctor(settings: RuntimeSettings | None = None) -> dict[str, Any]:
    """执行只读环境与安全基线自检，返回结构化诊断字典（不产生任何写副作用）。"""
    cfg = settings or RuntimeSettings()
    blocking_errors: list[str] = []
    checks: list[dict[str, Any]] = []

    # 1. 受控目标绑定校验
    target_info: dict[str, Any]
    try:
        target = validate_control_target(cfg)
        target_info = {
            "ok": True,
            "profile": target.profile,
            "tia_version": target.tia_version,
            "project_path": str(target.project_path),
            "plcsim_instance": target.plcsim_instance,
            "plc_ip": target.plc_ip,
            "device_name": target.device_name,
        }
        checks.append(
            {
                "name": "control_target",
                "ok": True,
                "detail": f"{target.profile} ({target.tia_version}, {target.plc_ip})",
            }
        )
    except TargetConfigurationError as exc:
        target_info = {"ok": False, "error": str(exc)}
        blocking_errors.append(f"受控目标配置异常: {exc}")
        checks.append({"name": "control_target", "ok": False, "detail": str(exc)})

    # 2. 互锁规则与安全位映射加载
    rules_path = cfg.resolved_interlock_rules_path()
    store = InterlockRuleStore(
        rules_path,
        safety_bit_overrides=cfg.safety_bit_addresses or None,
    )
    interlock_info: dict[str, Any] = {
        "ok": store.loaded,
        "path": str(rules_path),
        "rule_count": len(store.rules),
        "s7_write_address_count": len(store.s7_write_addresses),
        "safety_bit_mapping_count": len(store.safety_bit_addresses),
        "error": store.load_error,
    }
    if not store.loaded:
        blocking_errors.append(f"互锁规则加载失败: {store.load_error}")
    checks.append(
        {
            "name": "interlock_rules",
            "ok": store.loaded,
            "detail": (
                f"已加载 {len(store.rules)} 条规则, "
                f"{len(store.safety_bit_addresses)} 条安全位映射"
                if store.loaded
                else store.load_error
            ),
        }
    )

    # 3. 熔断器只读检查
    fuse_info = _check_fuse_readonly(cfg)
    fuse_ok = not bool(fuse_info["tripped"])
    if not fuse_ok:
        blocking_errors.append(f"熔断器处于熔断状态: {fuse_info['trip_reason']}")
    checks.append(
        {
            "name": "safety_fuse",
            "ok": fuse_ok,
            "detail": (
                "正常 (未熔断)"
                if fuse_ok
                else f"已熔断: {fuse_info['trip_reason']}"
            ),
        }
    )

    # 4. HMAC 审计链只读检查
    audit_info = _check_audit_chain_readonly(cfg)
    audit_ok = bool(audit_info["valid"])
    if not audit_ok:
        blocking_errors.append(f"HMAC 审计链异常: {audit_info['error']}")
    checks.append(
        {
            "name": "audit_chain",
            "ok": audit_ok,
            "detail": str(audit_info["status"]),
        }
    )

    # 5. 可选协议库检测（仅影响 live 模式连通提示，不阻断 simulator 离线就绪）
    optional_deps = {
        "snap7": importlib.util.find_spec("snap7") is not None,
        "asyncua": importlib.util.find_spec("asyncua") is not None,
        "pymodbus": importlib.util.find_spec("pymodbus") is not None,
    }
    checks.append(
        {
            "name": "optional_protocol_deps",
            "ok": True,
            "detail": ", ".join(
                f"{k}={'installed' if v else 'missing'}"
                for k, v in optional_deps.items()
            ),
        }
    )

    ready = len(blocking_errors) == 0
    return {
        "ready": ready,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "driver_mode": cfg.driver_mode.strip().lower(),
        "write_gate_enabled": cfg.write_enabled,
        "real_device_hard_disabled": True,
        "control_target": target_info,
        "interlock_rules": interlock_info,
        "fuse": fuse_info,
        "audit_chain": audit_info,
        "optional_dependencies": optional_deps,
        "checks": checks,
        "blocking_errors": blocking_errors,
    }
