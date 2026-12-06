"""HMAC-SHA256 链式防篡改审计日志（跨进程文件锁 + 敏感信息脱敏 + fail-closed）。"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
from datetime import UTC, datetime
from io import BufferedRandom
from pathlib import Path
from types import TracebackType
from typing import Any, cast

from plc_runtime_mcp.config import find_repo_root, is_production_environment

if os.name == "nt":
    import msvcrt

    def _lock_region(file_obj: BufferedRandom) -> None:
        file_obj.seek(0)
        msvcrt.locking(file_obj.fileno(), msvcrt.LK_LOCK, 1)

    def _unlock_region(file_obj: BufferedRandom) -> None:
        file_obj.seek(0)
        msvcrt.locking(file_obj.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock_region(file_obj: BufferedRandom) -> None:
        fcntl.flock(file_obj.fileno(), fcntl.LOCK_EX)

    def _unlock_region(file_obj: BufferedRandom) -> None:
        fcntl.flock(file_obj.fileno(), fcntl.LOCK_UN)


class _InterProcessLock:
    """基于 .lock 文件的跨进程互斥锁，防止多进程并发续链分叉。"""

    def __init__(self, lock_path: Path) -> None:
        self._lock_path = lock_path
        self._handle: BufferedRandom | None = None

    def __enter__(self) -> _InterProcessLock:
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = open(self._lock_path, "a+b")
        _lock_region(self._handle)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._handle is not None:
            try:
                _unlock_region(self._handle)
            finally:
                self._handle.close()
                self._handle = None


class AuditConfigurationError(RuntimeError):
    """审计配置不满足控制动作的 fail-closed 要求。"""


class AuditStorageError(RuntimeError):
    """审计存储不可写或链尾损坏。"""


_SENSITIVE_KEY = re.compile(
    r"\b(?:api[_-]?key|token|secret|password|passwd|authorization|credential|"
    r"private[_-]?key|confirmation[_-]?token)\b",
    re.IGNORECASE,
)
_SENSITIVE_VALUE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|authorization|credential|"
    r"private[_-]?key)\s*([=:])\s*([^\n,;]+)"
)
_ZERO_ANCHOR = "0" * 64


def redact_sensitive(value: Any, key: str = "") -> Any:
    """递归脱敏后再落盘，绝不把令牌、密码或密钥写入审计日志。"""
    if _SENSITIVE_KEY.search(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for k, v in value.items():  # pyright: ignore[reportUnknownVariableType]
            ks = str(k)  # pyright: ignore[reportUnknownArgumentType]
            result[ks] = redact_sensitive(v, ks)
        return result
    if isinstance(value, (list, tuple)):
        return [redact_sensitive(item, key) for item in value]  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, str):
        return _SENSITIVE_VALUE.sub(r"\1\2[REDACTED]", value)
    return value


def authenticated_actor(token: str, namespace: str = "mcp") -> str:
    """将已验证凭据转为不可逆指纹主体，不记录原始令牌。"""
    if not token or not token.strip():
        return ""
    safe_ns = re.sub(r"[^A-Za-z0-9_-]", "_", namespace) or "mcp"
    fp = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
    return f"{safe_ns}:{fp}"


def _compute_hash(entry: dict[str, Any], prev_hash: str, hmac_key: bytes) -> str:
    payload = json.dumps(entry, sort_keys=True, ensure_ascii=False) + prev_hash
    return hmac.new(hmac_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()


class AuditLogger:
    """不可篡改的 HMAC-SHA256 链式审计日志（JSON Lines）。"""

    def __init__(
        self,
        log_path: Path | str | None = None,
        *,
        hmac_key: str | bytes | None = None,
        production: bool | None = None,
    ) -> None:
        self.path: Path = (
            Path(log_path) if log_path else find_repo_root() / "logs" / "audit.log"
        )
        self.production: bool = (
            is_production_environment() if production is None else production
        )
        raw_key: str | bytes | None = (
            hmac_key if hmac_key is not None else os.environ.get("AUDIT_HMAC_KEY")
        )
        key_bytes = raw_key.encode("utf-8") if isinstance(raw_key, str) else raw_key
        if key_bytes:
            self._hmac_key = key_bytes
            self._ephemeral_key = False
        elif self.production:
            raise AuditConfigurationError(
                "生产控制环境必须配置 AUDIT_HMAC_KEY，拒绝执行控制动作"
            )
        else:
            self._hmac_key = os.urandom(32)
            self._ephemeral_key = True
        self._prev_hash: str = self._load_last_hash()

    @property
    def ephemeral_key(self) -> bool:
        return self._ephemeral_key

    def _ensure_storage_writable(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.flush()
        except OSError as exc:
            raise AuditStorageError(f"审计存储不可写: {exc}") from exc

    def _ensure_production_actor(self, actor: str, purpose: str) -> None:
        if self._ephemeral_key:
            raise AuditConfigurationError(
                "生产控制环境缺少持久 AUDIT_HMAC_KEY，拒绝执行控制动作"
            )
        if not actor.strip() or actor in {"ai", "ai-agent"}:
            raise AuditConfigurationError(
                f"{purpose}必须携带已认证操作者身份，拒绝执行控制动作"
            )

    def ensure_control_ready(self, actor: str) -> None:
        """控制写入前的 fail-closed 审计前置条件检查。"""
        if self.production or is_production_environment():
            self._ensure_production_actor(actor, "生产控制动作")
        try:
            self._ensure_storage_writable()
        except AuditStorageError:
            raise
        except OSError as exc:
            raise AuditStorageError(f"审计存储不可写: {exc}") from exc

    def begin_control_operation(
        self,
        operation: str,
        target: str,
        actor: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """先审计后执行：在任何控制副作用前写入审计意图，失败即阻断调用方。"""
        self.ensure_control_ready(actor)
        return self.log_operation(
            "control_intent",
            control_operation=operation,
            actor=actor,
            target=target,
            params=params or {},
        )

    def _load_last_hash(self) -> str:
        if not self.path.exists():
            return _ZERO_ANCHOR
        window = 65536
        last_error: Exception | None = None
        try:
            with open(self.path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                if size == 0:
                    return _ZERO_ANCHOR
                while True:
                    read_from = max(0, size - window)
                    f.seek(read_from)
                    tail = f.read(size - read_from).decode("utf-8", errors="replace")
                    lines = [ln for ln in tail.splitlines() if ln.strip()]
                    if not lines:
                        if read_from == 0:
                            raise AuditStorageError(
                                f"审计日志链尾缺少合法条目，拒绝静默重锚: {self.path}"
                            )
                        window *= 4
                        continue
                    try:
                        parsed = json.loads(lines[-1])
                    except json.JSONDecodeError as exc:
                        last_error = exc
                    else:
                        entry_hash: Any = (
                            cast(dict[str, Any], parsed).get("hash")
                            if isinstance(parsed, dict)
                            else None
                        )
                        if not isinstance(entry_hash, str) or len(entry_hash) != 64:
                            raise AuditStorageError(
                                f"审计日志链尾缺少合法 hash，拒绝静默重锚: {self.path}"
                            )
                        return entry_hash
                    if read_from == 0:
                        break
                    window *= 4
        except AuditStorageError:
            raise
        except OSError as exc:
            raise AuditStorageError(f"审计日志不可读: {exc}") from exc

        suffix = f"（最后错误: {last_error}）" if last_error else ""
        raise AuditStorageError(
            f"审计日志链尾损坏，拒绝静默重锚续链: {self.path}{suffix}"
        )

    def log(
        self,
        action: str,
        target: str,
        value: str = "",
        operator: str = "ai-agent",
        success: bool = True,
        detail: str = "",
    ) -> dict[str, Any]:
        if self.production or is_production_environment():
            self._ensure_production_actor(operator, "生产控制动作")
        entry: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "action": action,
            "target": target,
            "value": str(value),
            "operator": operator,
            "success": success,
            "detail": detail,
        }
        return self._write_entry(entry)

    def log_operation(self, operation: str, **kwargs: Any) -> dict[str, Any]:
        if self.production or is_production_environment():
            actor_val = kwargs.get("actor") or kwargs.get("operator") or ""
            self._ensure_production_actor(str(actor_val), "生产控制动作")
        entry: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "operation": operation,
            **kwargs,
        }
        return self._write_entry(entry)

    def _write_entry(self, entry: dict[str, Any]) -> dict[str, Any]:
        redacted: dict[str, Any] = redact_sensitive(entry)
        lock_path = self.path.with_name(self.path.name + ".lock")
        with _InterProcessLock(lock_path):
            prev_hash = self._load_last_hash()
            redacted["prev_hash"] = prev_hash
            body = {k: v for k, v in redacted.items() if k != "hash"}
            redacted["hash"] = _compute_hash(body, prev_hash, self._hmac_key)
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(redacted, ensure_ascii=False) + "\n")
                    f.flush()
            except OSError as exc:
                print(f"[audit] 审计日志写入失败: {exc}", file=sys.stderr)
                raise AuditStorageError(f"审计存储不可写: {exc}") from exc

        self._prev_hash = str(redacted["hash"])
        return redacted

    def verify(self) -> bool:
        """验证整条 HMAC 审计链完整性；文件不可读抛 AuditStorageError，篡改/损坏返回 False。"""
        if not self.path.exists():
            return True
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise AuditStorageError(
                f"verify(): 审计日志不可读 {self.path}: {exc}"
            ) from exc

        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        if raw and not lines:
            return False

        expected_prev = _ZERO_ANCHOR
        for line in lines:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                return False
            if not isinstance(entry, dict):
                return False
            typed_entry = cast(dict[str, Any], entry)
            if typed_entry.get("prev_hash") != expected_prev:
                return False
            entry_hash: Any = typed_entry.get("hash")
            if not isinstance(entry_hash, str) or len(entry_hash) != 64:
                return False
            body: dict[str, Any] = {
                str(k): v for k, v in typed_entry.items() if k != "hash"
            }
            if _compute_hash(body, expected_prev, self._hmac_key) != entry_hash:
                return False
            expected_prev = entry_hash
        return True

    def verify_chain(self) -> bool:
        """verify() 的语义别名：校验整条 HMAC-SHA256 哈希链完整性。"""
        return self.verify()

    def read_logs(
        self, operation: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        if not self.path.exists() or limit <= 0:
            return []
        entries: list[dict[str, Any]] = []
        raw_lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        for line in reversed(raw_lines):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if not isinstance(parsed, dict):
                continue
            typed_parsed = cast(dict[str, Any], parsed)
            if operation and typed_parsed.get("operation") != operation:
                continue
            entries.append({str(k): v for k, v in typed_parsed.items()})
            if len(entries) >= limit:
                break
        return list(reversed(entries))
