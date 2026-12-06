"""PersistentFuse 熔断器 fail-closed、原子持久化与人工确认复位测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from plc_runtime_mcp.safety import (
    AuditLogger,
    ConfirmationError,
    ConfirmationService,
    PersistentFuse,
)


def test_corrupted_state_file_trips_fuse_fail_closed(
    tmp_path: Path, audit_logger: AuditLogger
) -> None:
    state_file = tmp_path / "fuse_state.json"
    state_file.write_text("{ broken json", encoding="utf-8")

    f = PersistentFuse(state_file, max_errors=3, audit_logger=audit_logger)
    assert f.is_tripped is True
    assert "损坏" in f.status().trip_reason


def test_non_dict_state_file_trips_fuse_fail_closed(
    tmp_path: Path, audit_logger: AuditLogger
) -> None:
    state_file = tmp_path / "fuse_state.json"
    state_file.write_text("[1, 2, 3]", encoding="utf-8")

    f = PersistentFuse(state_file, max_errors=3, audit_logger=audit_logger)
    assert f.is_tripped is True


def test_consecutive_errors_trip_and_persist_atomically(
    tmp_path: Path, audit_logger: AuditLogger
) -> None:
    state_file = tmp_path / "fuse_state.json"
    f = PersistentFuse(state_file, max_errors=3, audit_logger=audit_logger)

    f.record_error("err1")
    f.record_error("err2")
    assert f.is_tripped is False
    f.record_error("err3")
    assert f.is_tripped is True
    assert not list(tmp_path.glob("*.tmp"))

    # 重启进程后熔断状态依然生效
    reloaded = PersistentFuse(state_file, max_errors=3, audit_logger=audit_logger)
    assert reloaded.is_tripped is True
    assert reloaded.consecutive_errors == 3

    # 熔断事件已同步进 HMAC 审计链且链完整
    assert audit_logger.verify() is True
    logs = audit_logger.read_logs(limit=10)
    assert any(entry.get("action") == "fuse_tripped" for entry in logs)


def test_save_failure_preserves_existing_state_file(
    tmp_path: Path,
    audit_logger: AuditLogger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_file = tmp_path / "fuse_state.json"
    f = PersistentFuse(state_file, max_errors=1, audit_logger=audit_logger)
    f.record_error("boom")
    assert json.loads(state_file.read_text(encoding="utf-8"))["tripped"] is True

    def broken_write(*_args: object, **_kwargs: object) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", broken_write)
    f.record_error("another")
    assert json.loads(state_file.read_text(encoding="utf-8"))["tripped"] is True


def test_reset_fuse_requires_valid_confirmation_token(
    tmp_path: Path,
    audit_logger: AuditLogger,
    confirmation_service: ConfirmationService,
) -> None:
    f = PersistentFuse(tmp_path / "fuse.json", max_errors=1, audit_logger=audit_logger)
    f.record_error("fault")
    assert f.is_tripped is True

    with pytest.raises(ConfirmationError):
        f.reset(
            confirmation_token="",
            operator="op-a",
            device_id="s7:192.168.0.1:0:1",
            confirmation_service=confirmation_service,
        )

    token = confirmation_service.issue(
        operator="op-a",
        approver="op-b",
        target="safety.fuse_reset",
        value="reset",
        device_id="s7:192.168.0.1:0:1",
        audit_id="audit-1",
    )
    msg = f.reset(
        confirmation_token=token,
        operator="op-a",
        device_id="s7:192.168.0.1:0:1",
        confirmation_service=confirmation_service,
    )
    assert "已复位" in msg
    assert f.is_tripped is False
    assert f.consecutive_errors == 0
