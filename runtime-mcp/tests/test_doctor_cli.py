"""plc-runtime-mcp --doctor 只读诊断 CLI 测试。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from plc_runtime_mcp.config import RuntimeSettings
from plc_runtime_mcp.doctor import run_doctor
from plc_runtime_mcp.safety import AuditLogger, PersistentFuse
from plc_runtime_mcp.server import main


def test_doctor_ready_and_readonly_on_clean_environment(
    tmp_path: Path,
    repo_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    audit_path = tmp_path / "logs" / "audit.log"
    fuse_path = tmp_path / "logs" / "fuse_state.json"

    monkeypatch.setenv("PLC_TARGET_PROFILE", "isolated_plcsim_v21")
    monkeypatch.setenv("TIA_VERSION", "V21")
    monkeypatch.setenv("TIA_PROJECT_PATH", "demo_V21.ap21")
    monkeypatch.setenv("PLCSIM_INSTANCE", "factoryio")
    monkeypatch.setenv("PLCSIM_TARGET_IP", "192.168.0.1")
    monkeypatch.setenv("TIA_DEVICE_NAME", "S7-1500/ET200MP station_1")
    monkeypatch.setenv("INTERLOCK_RULES_PATH", str(repo_root / "config" / "interlock-rules.yml"))
    monkeypatch.setenv("AUDIT_LOG_PATH", str(audit_path))
    monkeypatch.setenv("FUSE_STATE_PATH", str(fuse_path))
    monkeypatch.setenv("AUDIT_HMAC_KEY", "doctor-test-hmac")
    monkeypatch.setenv("PLC_DRIVER_MODE", "simulator")
    monkeypatch.setenv("PLC_ALLOW_WRITE", "false")

    exit_code = main(["--doctor"])
    assert exit_code == 0

    captured = capsys.readouterr()
    report = cast(dict[str, Any], json.loads(captured.out))
    assert report["ready"] is True
    assert report["driver_mode"] == "simulator"
    assert report["write_gate_enabled"] is False
    assert report["real_device_hard_disabled"] is True
    assert report["control_target"]["ok"] is True
    assert report["interlock_rules"]["ok"] is True
    assert report["interlock_rules"]["rule_count"] >= 1
    assert report["fuse"]["tripped"] is False
    assert report["audit_chain"]["status"] == "not_initialized"
    assert report["audit_chain"]["valid"] is True
    assert set(report["optional_dependencies"].keys()) == {"snap7", "asyncua", "pymodbus"}
    assert report["blocking_errors"] == []

    # 严格零写副作用：不得自动新建 audit.log 或 fuse_state.json
    assert not audit_path.exists()
    assert not fuse_path.exists()


def test_doctor_detects_blocking_target_rules_fuse_and_tampered_audit(
    tmp_path: Path, repo_root: Path
) -> None:
    rules_path = repo_root / "config" / "interlock-rules.yml"

    # 1. 目标漂移 → ready=False
    bad_target = RuntimeSettings(
        PLC_TARGET_PROFILE="prod_line_9",
        INTERLOCK_RULES_PATH=str(rules_path),
        AUDIT_LOG_PATH=str(tmp_path / "a1.log"),
        FUSE_STATE_PATH=str(tmp_path / "f1.json"),
    )
    rep_target = run_doctor(bad_target)
    assert rep_target["ready"] is False
    assert rep_target["control_target"]["ok"] is False

    # 2. 互锁规则缺失 → ready=False
    bad_rules = RuntimeSettings(
        INTERLOCK_RULES_PATH=str(tmp_path / "missing_rules.yml"),
        AUDIT_LOG_PATH=str(tmp_path / "a2.log"),
        FUSE_STATE_PATH=str(tmp_path / "f2.json"),
    )
    rep_rules = run_doctor(bad_rules)
    assert rep_rules["ready"] is False
    assert rep_rules["interlock_rules"]["ok"] is False

    # 3. 熔断器已触发 → ready=False
    fuse_path = tmp_path / "tripped_fuse.json"
    fuse = PersistentFuse(fuse_path, max_errors=1)
    fuse.record_error("simulated trip")
    rep_fuse = run_doctor(
        RuntimeSettings(
            INTERLOCK_RULES_PATH=str(rules_path),
            AUDIT_LOG_PATH=str(tmp_path / "a3.log"),
            FUSE_STATE_PATH=str(fuse_path),
        )
    )
    assert rep_fuse["ready"] is False
    assert rep_fuse["fuse"]["tripped"] is True

    # 4. 审计日志存在且合法 → valid；篡改后 → ready=False
    audit_path = tmp_path / "verified_audit.log"
    logger = AuditLogger(audit_path, hmac_key="doc-key")
    logger.log("write", "DB1.MotorSpeed", "100", operator="op1")
    logger.log("write", "DB1.MotorSpeed", "200", operator="op1")

    ok_rep = run_doctor(
        RuntimeSettings(
            INTERLOCK_RULES_PATH=str(rules_path),
            AUDIT_LOG_PATH=str(audit_path),
            FUSE_STATE_PATH=str(tmp_path / "f4.json"),
            AUDIT_HMAC_KEY="doc-key",
        )
    )
    assert ok_rep["ready"] is True
    assert ok_rep["audit_chain"]["status"] == "valid"

    lines = audit_path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["value"] = "999"
    lines[0] = json.dumps(tampered, ensure_ascii=False)
    audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    bad_audit_rep = run_doctor(
        RuntimeSettings(
            INTERLOCK_RULES_PATH=str(rules_path),
            AUDIT_LOG_PATH=str(audit_path),
            FUSE_STATE_PATH=str(tmp_path / "f4.json"),
            AUDIT_HMAC_KEY="doc-key",
        )
    )
    assert bad_audit_rep["ready"] is False
    assert bad_audit_rep["audit_chain"]["status"] == "tampered_or_corrupt"


def test_doctor_subprocess_and_help_exit_codes(
    tmp_path: Path, repo_root: Path
) -> None:
    exe = shutil.which("plc-runtime-mcp")
    cmd = [exe, "--doctor"] if exe else [sys.executable, "-m", "plc_runtime_mcp.server", "--doctor"]
    env = dict(os.environ)
    env["INTERLOCK_RULES_PATH"] = str(repo_root / "config" / "interlock-rules.yml")
    env["AUDIT_LOG_PATH"] = str(tmp_path / "sub_audit.log")
    env["FUSE_STATE_PATH"] = str(tmp_path / "sub_fuse.json")
    env["AUDIT_HMAC_KEY"] = "sub-key"

    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    parsed = cast(dict[str, Any], json.loads(proc.stdout))
    assert parsed["ready"] is True

    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])
    assert exc_info.value.code == 0
