"""runtime-mcp 离线测试共享 Fixture（全隔离 tmp_path，零本机状态污染）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from plc_runtime_mcp.config import RuntimeSettings, find_repo_root
from plc_runtime_mcp.safety import (
    AuditLogger,
    ConfirmationService,
    PersistentFuse,
    SafetyGate,
)


@pytest.fixture()
def repo_root() -> Path:
    return find_repo_root()


@pytest.fixture()
def isolated_settings(tmp_path: Path, repo_root: Path) -> RuntimeSettings:
    return RuntimeSettings(
        PLC_ALLOW_WRITE="false",
        RUNTIME_ALLOW_WRITE="false",
        INTERLOCK_RULES_PATH=str(repo_root / "config" / "interlock-rules.yml"),
        AUDIT_LOG_PATH=str(tmp_path / "audit.log"),
        FUSE_STATE_PATH=str(tmp_path / "fuse_state.json"),
        AUDIT_HMAC_KEY="pytest-hmac-key-v2",
        SAFETY_CONFIRMATION_SECRET="pytest-confirm-secret-v2",
        SAFETY_CONFIRMATION_STORE=str(tmp_path / "confirmations.sqlite3"),
        PLC_DRIVER_MODE="simulator",
    )


@pytest.fixture()
def writable_settings(tmp_path: Path, repo_root: Path) -> RuntimeSettings:
    return RuntimeSettings(
        PLC_ALLOW_WRITE="true",
        RUNTIME_ALLOW_WRITE="false",
        INTERLOCK_RULES_PATH=str(repo_root / "config" / "interlock-rules.yml"),
        AUDIT_LOG_PATH=str(tmp_path / "audit.log"),
        FUSE_STATE_PATH=str(tmp_path / "fuse_state.json"),
        AUDIT_HMAC_KEY="pytest-hmac-key-v2",
        SAFETY_CONFIRMATION_SECRET="pytest-confirm-secret-v2",
        SAFETY_CONFIRMATION_STORE=str(tmp_path / "confirmations.sqlite3"),
        PLC_DRIVER_MODE="simulator",
    )


@pytest.fixture()
def audit_logger(tmp_path: Path) -> AuditLogger:
    return AuditLogger(tmp_path / "audit.log", hmac_key="pytest-hmac-key-v2")


@pytest.fixture()
def confirmation_service(tmp_path: Path) -> ConfirmationService:
    svc = ConfirmationService(
        secret="pytest-confirm-secret-v2",
        store_path=tmp_path / "confirmations.sqlite3",
    )
    return svc


@pytest.fixture()
def fuse(tmp_path: Path, audit_logger: AuditLogger) -> PersistentFuse:
    return PersistentFuse(
        tmp_path / "fuse_state.json", max_errors=3, audit_logger=audit_logger
    )


@pytest.fixture()
def safety_gate(writable_settings: RuntimeSettings) -> SafetyGate:
    gate = SafetyGate(
        settings=writable_settings,
        bit_reader=lambda _addr: True,
    )
    return gate
