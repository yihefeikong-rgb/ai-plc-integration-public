"""确定性安全护栏包（6 条安全不变量统一实现）。"""

from plc_runtime_mcp.safety.confirmation import ConfirmationError, ConfirmationService
from plc_runtime_mcp.safety.fuse import FuseStatus, PersistentFuse
from plc_runtime_mcp.safety.gate import SafetyGate, SafetyResult
from plc_runtime_mcp.safety.hmac_audit import (
    AuditConfigurationError,
    AuditLogger,
    AuditStorageError,
    authenticated_actor,
    redact_sensitive,
)
from plc_runtime_mcp.safety.interlock import (
    EstopLatch,
    InterlockConfigError,
    InterlockRule,
    InterlockRuleStore,
    S7AddressMapping,
    bit_is_set,
    normalize_s7_address,
)
from plc_runtime_mcp.safety.risk_levels import (
    RISK_POLICIES,
    RiskLevel,
    RiskPolicy,
    is_default_disabled,
    requires_backup,
    requires_confirmation,
)
from plc_runtime_mcp.safety.shadow_sim import (
    FORBIDDEN_PATTERNS,
    PreWriteChecker,
    ShadowResult,
    ShadowSimulator,
    is_forbidden_tag_name,
)
from plc_runtime_mcp.safety.validator import (
    CONFIRM_PATTERNS,
    AsyncBitReader,
    BitReader,
    ValidationResult,
    WriteValidator,
)

__all__ = [
    "AsyncBitReader",
    "AuditConfigurationError",
    "AuditLogger",
    "AuditStorageError",
    "BitReader",
    "CONFIRM_PATTERNS",
    "ConfirmationError",
    "ConfirmationService",
    "EstopLatch",
    "FORBIDDEN_PATTERNS",
    "FuseStatus",
    "InterlockConfigError",
    "InterlockRule",
    "InterlockRuleStore",
    "PersistentFuse",
    "PreWriteChecker",
    "RISK_POLICIES",
    "RiskLevel",
    "RiskPolicy",
    "S7AddressMapping",
    "SafetyGate",
    "SafetyResult",
    "ShadowResult",
    "ShadowSimulator",
    "ValidationResult",
    "WriteValidator",
    "authenticated_actor",
    "bit_is_set",
    "is_default_disabled",
    "is_forbidden_tag_name",
    "normalize_s7_address",
    "redact_sensitive",
    "requires_backup",
    "requires_confirmation",
]
