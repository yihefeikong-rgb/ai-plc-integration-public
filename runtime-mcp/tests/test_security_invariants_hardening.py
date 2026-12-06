"""6 条安全不变量边界、篡改、并发与假阳性免疫硬化压测。"""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from plc_runtime_mcp.config import RuntimeSettings
from plc_runtime_mcp.linters import lint_scl
from plc_runtime_mcp.safety import (
    AuditLogger,
    ConfirmationError,
    ConfirmationService,
    PersistentFuse,
    SafetyGate,
    WriteValidator,
)


def test_hmac_audit_detects_middle_line_payload_and_prev_hash_tampering(
    tmp_path: Path,
) -> None:
    log_path = tmp_path / "audit.log"
    logger = AuditLogger(log_path, hmac_key="hardening-hmac-key")
    logger.log("write", "DB1.MotorSpeed", "100", operator="op1")
    logger.log("write", "DB1.MotorSpeed", "200", operator="op1")
    logger.log("write", "DB1.MotorSpeed", "300", operator="op1")
    assert logger.verify_chain() is True

    original_lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(original_lines) == 3

    # 1. 篡改中间第 2 行 payload
    tampered_payload = list(original_lines)
    row2 = json.loads(tampered_payload[1])
    row2["value"] = "9999"
    tampered_payload[1] = json.dumps(row2, ensure_ascii=False)
    log_path.write_text("\n".join(tampered_payload) + "\n", encoding="utf-8")
    assert logger.verify_chain() is False

    # 2. 恢复第 2 行后篡改第 3 行 prev_hash
    tampered_prev = list(original_lines)
    row3 = json.loads(tampered_prev[2])
    row3["prev_hash"] = "f" * 64
    tampered_prev[2] = json.dumps(row3, ensure_ascii=False)
    log_path.write_text("\n".join(tampered_prev) + "\n", encoding="utf-8")
    assert logger.verify_chain() is False


@pytest.mark.asyncio
async def test_audit_storage_unwritable_fails_closed_before_write(
    tmp_path: Path, repo_root: Path
) -> None:
    # 将审计路径置于普通文件之下，真实触发 OS 级别不可写 OSError
    blocker_file = tmp_path / "not_a_directory"
    blocker_file.write_text("occupied", encoding="utf-8")
    unwritable_audit = blocker_file / "audit.log"

    settings = RuntimeSettings(
        PLC_ALLOW_WRITE="true",
        INTERLOCK_RULES_PATH=str(repo_root / "config" / "interlock-rules.yml"),
        AUDIT_LOG_PATH=str(unwritable_audit),
        FUSE_STATE_PATH=str(tmp_path / "fuse.json"),
        AUDIT_HMAC_KEY="unwritable-test-key",
        SAFETY_CONFIRMATION_SECRET="unwritable-confirm-secret",
        SAFETY_CONFIRMATION_STORE=str(tmp_path / "confirm.sqlite3"),
    )
    gate = SafetyGate(settings=settings, bit_reader=lambda _: True)
    driver_called = False

    async def _write() -> None:
        nonlocal driver_called
        driver_called = True

    res = await gate.execute_safe_write(
        protocol="s7",
        tag_name="DB2.Setpoint",
        value=42,
        device_id="s7:192.168.0.1:0:1",
        write_fn=_write,
        target_ip="192.168.0.1",
    )
    assert res.allowed is False
    assert "先审计后执行" in res.reason
    assert driver_called is False


@pytest.mark.asyncio
async def test_fuse_persists_across_instances_and_requires_one_time_token_reset(
    tmp_path: Path, repo_root: Path
) -> None:
    fuse_path = tmp_path / "fuse_state.json"
    audit_path = tmp_path / "audit.log"
    confirm_store = tmp_path / "confirm.sqlite3"
    settings = RuntimeSettings(
        PLC_ALLOW_WRITE="true",
        INTERLOCK_RULES_PATH=str(repo_root / "config" / "interlock-rules.yml"),
        AUDIT_LOG_PATH=str(audit_path),
        FUSE_STATE_PATH=str(fuse_path),
        AUDIT_HMAC_KEY="fuse-persist-key",
        SAFETY_CONFIRMATION_SECRET="fuse-confirm-secret",
        SAFETY_CONFIRMATION_STORE=str(confirm_store),
        SAFETY_MAX_CONSECUTIVE_ERRORS="3",
    )

    gate_a = SafetyGate(settings=settings, bit_reader=lambda _: True)
    for idx in range(3):
        gate_a.fuse.record_error(f"fault-{idx}", operator="op-a")
    assert gate_a.fuse.is_tripped is True
    del gate_a

    # 新建独立 SafetyGate 实例 B：仍必须保持熔断并拦截合法写入
    gate_b = SafetyGate(settings=settings, bit_reader=lambda _: True)
    assert gate_b.fuse.is_tripped is True

    async def _noop() -> None:
        return None

    blocked = await gate_b.execute_safe_write(
        protocol="s7",
        tag_name="DB2.Setpoint",
        value=10,
        device_id="s7:192.168.0.1:0:1",
        write_fn=_noop,
        target_ip="192.168.0.1",
    )
    assert blocked.allowed is False
    assert "熔断" in blocked.reason

    with pytest.raises(ConfirmationError):
        gate_b.reset_fuse(
            confirmation_token="invalid.token",
            operator="op-a",
            device_id="s7:192.168.0.1:0:1",
        )
    assert gate_b.fuse.is_tripped is True

    confirm_svc = ConfirmationService(
        secret="fuse-confirm-secret", store_path=confirm_store
    )
    reset_token = confirm_svc.issue(
        operator="op-a",
        approver="op-b",
        target="safety.fuse_reset",
        value="reset",
        device_id="s7:192.168.0.1:0:1",
        audit_id="fuse-reset-1",
    )
    msg = gate_b.reset_fuse(
        confirmation_token=reset_token,
        operator="op-a",
        device_id="s7:192.168.0.1:0:1",
    )
    assert "已复位" in msg
    assert gate_b.fuse.is_tripped is False

    # 同一令牌重放必须被拒绝
    with pytest.raises(ConfirmationError, match="已使用"):
        gate_b.reset_fuse(
            confirmation_token=reset_token,
            operator="op-a",
            device_id="s7:192.168.0.1:0:1",
        )


@pytest.mark.asyncio
async def test_concurrent_cooldown_and_audit_chain_serialization(
    tmp_path: Path, repo_root: Path
) -> None:
    audit_path = tmp_path / "concurrent_audit.log"
    confirm_store = tmp_path / "concurrent_confirm.sqlite3"
    settings = RuntimeSettings(
        PLC_ALLOW_WRITE="true",
        INTERLOCK_RULES_PATH=str(repo_root / "config" / "interlock-rules.yml"),
        AUDIT_LOG_PATH=str(audit_path),
        FUSE_STATE_PATH=str(tmp_path / "concurrent_fuse.json"),
        AUDIT_HMAC_KEY="concurrent-hmac-key",
        SAFETY_CONFIRMATION_SECRET="concurrent-confirm-secret",
        SAFETY_CONFIRMATION_STORE=str(confirm_store),
        SAFETY_WRITE_CONFIRM="false",
        SAFETY_MAX_CONSECUTIVE_ERRORS="50",
    )
    gate = SafetyGate(settings=settings, bit_reader=lambda _: True)
    writes: list[int] = []

    async def _attempt(val: int) -> bool:
        async def _write() -> None:
            writes.append(val)

        res = await gate.execute_safe_write(
            protocol="s7",
            tag_name="DB1.HeaterPower",  # 冷却时间 5s
            value=val,
            device_id="s7:192.168.0.1:0:1",
            write_fn=_write,
            target_ip="192.168.0.1",
        )
        return res.allowed

    async_results = await asyncio.gather(*[_attempt(40 + i) for i in range(10)])
    assert async_results.count(True) == 1
    assert len(writes) == 1
    assert gate.audit.verify_chain() is True

    # 多线程并发触发 WriteValidator 冷却 + AuditLogger 写入，验证线程安全与审计链不损坏
    validator = WriteValidator(
        rules_path=repo_root / "config" / "interlock-rules.yml",
        fuse=PersistentFuse(tmp_path / "mt_fuse.json", max_errors=50),
        write_confirm=False,
        bit_reader=lambda _: True,
    )
    mt_logger = AuditLogger(tmp_path / "mt_audit.log", hmac_key="mt-hmac-key")

    def _worker(idx: int) -> bool:
        res = validator.validate("DB1.HeaterPower", 30 + idx)
        mt_logger.log("concurrent_check", "DB1.HeaterPower", str(30 + idx), success=res.allowed)
        return res.allowed

    with ThreadPoolExecutor(max_workers=8) as pool:
        mt_results = list(pool.map(_worker, range(12)))

    assert mt_results.count(True) == 1
    assert mt_logger.verify_chain() is True
    assert len(mt_logger.read_logs(limit=50)) == 12


def test_scl_lint_false_positive_boundaries_in_comments_and_strings() -> None:
    scl = """
// 行注释：IF FOR WHILE CASE MB_CLIENT String[32] TON(IN := TRUE) EN := TRUE DONE := FALSE
(* 块注释出现未闭合语句与禁用指令：
   IF #x THEN
   MB_CLIENT(REQ := TRUE, EN := TRUE, DONE := #d);
   sBad : String[64];
*)
FUNCTION_BLOCK "EdgeSafeFB"
VAR_INPUT
    iEnable : Bool;
    iNote : String;
END_VAR
VAR
    #tonWait : TON_TIME;
    sLiteral : String := 'It''s safe: IF END_IF MB_CLIENT TON(IN := TRUE) DONE := 1';
END_VAR
BEGIN
    #tonWait(
        IN := #iEnable,
        PT := T#2S,
        Q => #bReady
    );
    IF #bReady THEN
        #sLiteral := 'IF CASE FOR MB_CLIENT';
    END_IF;
END_FUNCTION_BLOCK
"""
    assert lint_scl(scl) == []
