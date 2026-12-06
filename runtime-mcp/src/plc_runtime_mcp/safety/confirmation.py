"""跨进程一次性人工确认令牌（HMAC-SHA256 + SQLite 原子消费 + 双人确认）。"""

from __future__ import annotations

import base64
import contextlib
import decimal
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, cast


class ConfirmationError(RuntimeError):
    """确认令牌缺失、无效、过期或已消费时抛出。"""


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _values_equal(left: Any, right: Any) -> bool:
    if not isinstance(left, bool) and not isinstance(right, bool):
        try:
            left_num = decimal.Decimal(str(left))
            right_num = decimal.Decimal(str(right))
        except (decimal.InvalidOperation, ValueError):
            pass
        else:
            if left_num.is_finite() and right_num.is_finite():
                return left_num == right_num
    return _canonical(left) == _canonical(right)


_USED_TOKEN_RETENTION_SECONDS = 7 * 24 * 3600


class ConfirmationService:
    """签发并原子消费绑定到单次写入/复位的双人确认令牌。"""

    def __init__(
        self,
        *,
        secret: str | None = None,
        store_path: Path | str | None = None,
    ) -> None:
        raw_secret = (
            secret
            if secret is not None
            else os.environ.get("SAFETY_CONFIRMATION_SECRET", "")
        )
        self._secret = raw_secret.encode("utf-8")
        default_store = Path(tempfile.gettempdir()) / "ai-plc-v2-confirmations.sqlite3"
        resolved_store = (
            store_path or os.environ.get("SAFETY_CONFIRMATION_STORE") or default_store
        )
        self._store_path = Path(resolved_store)
        self._db_lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    def close(self) -> None:
        with self._db_lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _require_secret(self) -> None:
        if not self._secret:
            raise ConfirmationError("未配置确认令牌密钥")

    def _connection(self) -> sqlite3.Connection:
        try:
            if self._conn is None:
                self._store_path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(
                    self._store_path,
                    timeout=5,
                    isolation_level=None,
                    check_same_thread=False,
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS used_confirmation_tokens "
                    "(nonce TEXT PRIMARY KEY, used_at INTEGER NOT NULL)"
                )
                self._conn = conn
            return self._conn
        except sqlite3.Error as exc:
            raise ConfirmationError("确认令牌消费记录不可写") from exc

    def issue(
        self,
        *,
        operator: str,
        approver: str,
        target: str,
        value: Any,
        device_id: str,
        audit_id: str,
        ttl_seconds: int = 60,
    ) -> str:
        self._require_secret()
        if not approver or approver == operator:
            raise ConfirmationError("确认人必须与操作者不同")
        if not target or not device_id or not audit_id:
            raise ConfirmationError("确认令牌缺少绑定信息")
        if ttl_seconds < 1 or ttl_seconds > 300:
            raise ConfirmationError("确认令牌 TTL 必须在 1..300 秒之间")

        now = int(time.time())
        payload: dict[str, Any] = {
            "v": 1,
            "nonce": secrets.token_urlsafe(24),
            "issued_at": now,
            "expires_at": now + ttl_seconds,
            "operator": operator,
            "approver": approver,
            "target": target,
            "value": value,
            "device_id": device_id,
            "audit_id": audit_id,
        }
        try:
            encoded = base64.urlsafe_b64encode(
                _canonical(payload).encode("utf-8")
            ).rstrip(b"=")
        except (TypeError, ValueError) as exc:
            raise ConfirmationError("确认令牌载荷不可序列化") from exc
        signature = hmac.new(self._secret, encoded, hashlib.sha256).hexdigest()
        return f"{encoded.decode('ascii')}.{signature}"

    def _decode(self, token: str) -> dict[str, Any]:
        self._require_secret()
        try:
            encoded, supplied_sig = token.rsplit(".", 1)
            expected_sig = hmac.new(
                self._secret, encoded.encode("ascii"), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(supplied_sig, expected_sig):
                raise ConfirmationError("确认令牌签名无效")
            padding = "=" * (-len(encoded) % 4)
            decoded = json.loads(
                base64.urlsafe_b64decode(encoded + padding).decode("utf-8")
            )
        except ConfirmationError:
            raise
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConfirmationError("确认令牌格式无效") from exc
        if not isinstance(decoded, dict):
            raise ConfirmationError("确认令牌载荷格式无效")
        typed_decoded = cast(dict[str, Any], decoded)
        return {str(k): v for k, v in typed_decoded.items()}

    def consume(
        self,
        token: str,
        *,
        operator: str,
        target: str,
        value: Any,
        device_id: str,
    ) -> dict[str, Any]:
        payload = self._decode(token)
        if int(payload.get("expires_at", 0)) < int(time.time()):
            raise ConfirmationError("确认令牌已过期")
        if payload.get("operator") != operator:
            raise ConfirmationError("确认令牌操作者不匹配")
        if payload.get("target") != target:
            raise ConfirmationError("确认令牌目标不匹配")
        try:
            if not _values_equal(payload.get("value"), value):
                raise ConfirmationError("确认令牌值不匹配")
        except (TypeError, ValueError) as exc:
            raise ConfirmationError("确认令牌值不可序列化") from exc
        if payload.get("device_id") != device_id:
            raise ConfirmationError("确认令牌设备身份不匹配")

        nonce = payload.get("nonce")
        if not isinstance(nonce, str) or not nonce:
            raise ConfirmationError("确认令牌缺少随机标识")

        with self._db_lock:
            conn = self._connection()
            now = int(time.time())
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute(
                        "DELETE FROM used_confirmation_tokens WHERE used_at < ?",
                        (now - _USED_TOKEN_RETENTION_SECONDS,),
                    )
                    conn.execute(
                        "INSERT INTO used_confirmation_tokens (nonce, used_at) "
                        "VALUES (?, ?)",
                        (nonce, now),
                    )
                    conn.execute("COMMIT")
                except BaseException:
                    with contextlib.suppress(sqlite3.Error):
                        conn.execute("ROLLBACK")
                    raise
            except sqlite3.IntegrityError as exc:
                raise ConfirmationError("确认令牌已使用") from exc
            except sqlite3.Error as exc:
                raise ConfirmationError("确认令牌消费记录不可写") from exc
        return payload
