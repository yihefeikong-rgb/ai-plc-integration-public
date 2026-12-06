"""SCL 外部源代码静态校验器（强类型迁移自 tia-mcp/scl_lint.py，基于 TIA V21 实测规则）。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SclLintIssue:
    rule: str
    line: int
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "line": self.line, "message": self.message}


def _strip_strings_and_comments(code: str) -> str:
    """将字符串字面量、块注释、行注释替换为等长空格，保留行号以消除假阳性。"""
    result = list(code)

    # Pass 1: 块注释 (* ... *)
    i = 0
    while i < len(result) - 1:
        if result[i] == "(" and result[i + 1] == "*":
            j = i + 2
            while j < len(result) - 1:
                if result[j] == "*" and result[j + 1] == ")":
                    j += 2
                    break
                j += 1
            for k in range(i, min(j, len(result))):
                if result[k] != "\n":
                    result[k] = " "
            i = j
        else:
            i += 1

    # Pass 2: 行注释 //
    i = 0
    while i < len(result) - 1:
        if result[i] == "/" and result[i + 1] == "/":
            j = i
            while j < len(result) and result[j] != "\n":
                result[j] = " "
                j += 1
            i = j
        else:
            i += 1

    # Pass 3: 字符串字面量 '...'（支持 '' 转义）
    i = 0
    while i < len(result):
        if result[i] == "'":
            j = i + 1
            while j < len(result):
                if result[j] == "'":
                    if j + 1 < len(result) and result[j + 1] == "'":
                        j += 2
                        continue
                    j += 1
                    break
                if result[j] == "\n":
                    break
                j += 1
            for k in range(i, min(j, len(result))):
                if result[k] != "\n":
                    result[k] = " "
            i = j
        else:
            i += 1

    return "".join(result)


def _flatten_function_calls(code: str) -> str:
    """合并跨行括号调用为单行，同时保持行号不变。"""
    lines = list(code.split("\n"))
    n = len(lines)
    skip_until = 0

    for i in range(n):
        if i < skip_until:
            continue
        depth = 0
        for ch in lines[i]:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
        if depth == 0:
            continue

        j = i + 1
        while j < n and depth > 0:
            for ch in lines[j]:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
            j += 1

        if depth == 0 and j > i + 1:
            merged = lines[i]
            for k in range(i + 1, j):
                merged += " " + lines[k]
            lines[i] = merged
            for k in range(i + 1, j):
                lines[k] = ""
            skip_until = j

    return "\n".join(lines)


_STRING_LEN_RE = re.compile(r"\b(String|WString)\s*\[\s*\d+\s*\]", re.IGNORECASE)

_IEC_INSTANCE_NAMES: frozenset[str] = frozenset(
    {
        "TON",
        "TON_TIME",
        "TOF",
        "TOF_TIME",
        "TP",
        "TP_TIME",
        "R_TRIG",
        "F_TRIG",
        "CTU",
        "CTD",
        "CTUD",
        "CTU_INT",
        "CTD_INT",
        "CTUD_INT",
        "TSEND_C",
        "TRCV_C",
        "TCON",
        "TDISCON",
        "MB_COMM_LOAD",
        "MB_MASTER",
        "MB_SLAVE",
        "MB_SERVER",
    }
)

_IEC_CALL_WITHOUT_HASH_RE = re.compile(
    r"(?<![#\w])(\w+)\s*\(\s*(IN\s*:=|CLK\s*:=|CU\s*:=|CD\s*:=|REQ\s*:=|EN_R\s*:=|CONT\s*:=|PT\s*:=)",
    re.IGNORECASE,
)
_EMPTY_IEC_CALL_RE = re.compile(r"(?<![#\w])(\w+)\s*\(\s*\)", re.IGNORECASE)
_TSEND_EN_RE = re.compile(r"\b(EN\s*:=|ENO\s*=>)", re.IGNORECASE)
_MB_CLIENT_RE = re.compile(r"\bMB_CLIENT\b", re.IGNORECASE)

_BLOCK_PAIRS: dict[str, str] = {
    "IF": "END_IF",
    "CASE": "END_CASE",
    "FOR": "END_FOR",
    "WHILE": "END_WHILE",
    "REPEAT": "END_REPEAT",
}

_KNOWN_OUTPUT_PARAMS: frozenset[str] = frozenset(
    {
        "DONE",
        "BUSY",
        "ERROR",
        "STATUS",
        "NDR",
        "RCVD_LEN",
        "RET_VAL",
        "OUT",
        "Q",
        "ET",
        "CV",
    }
)


def _check_no_string_len_in_var(scl_code: str) -> list[SclLintIssue]:
    issues: list[SclLintIssue] = []
    lines = scl_code.split("\n")
    in_forbidden_var = False
    nesting = 0

    for i, line in enumerate(lines, 1):
        if re.match(r"^\s*(VAR_INPUT|VAR_IN_OUT)\s*$", line, re.IGNORECASE):
            in_forbidden_var = True
            nesting = 0
            continue
        if re.match(
            r"^\s*(VAR_TEMP|VAR|VAR_OUTPUT|VAR_CONSTANT)\s*$", line, re.IGNORECASE
        ):
            in_forbidden_var = False
            continue

        if in_forbidden_var:
            if re.match(
                r"^\s*(VAR_INPUT|VAR_IN_OUT|VAR_OUTPUT|VAR_TEMP|VAR\b)",
                line,
                re.IGNORECASE,
            ):
                nesting += 1
            if re.match(r"^\s*END_VAR\s*$", line, re.IGNORECASE):
                if nesting > 0:
                    nesting -= 1
                else:
                    in_forbidden_var = False

            match = _STRING_LEN_RE.search(line)
            if match:
                issues.append(
                    SclLintIssue(
                        rule="NO_STRING_LEN_IN_VAR",
                        line=i,
                        message=(
                            f"VAR_INPUT/VAR_IN_OUT 中禁止带长度: {match.group(0)}，"
                            f"应改为 {match.group(1)}（无长度）"
                        ),
                    )
                )
    return issues


def _check_iec_instance_without_hash(scl_code: str) -> list[SclLintIssue]:
    issues: list[SclLintIssue] = []
    for i, line in enumerate(scl_code.split("\n"), 1):
        code_part = line.split("//")[0]

        for m_empty in _EMPTY_IEC_CALL_RE.finditer(code_part):
            name = m_empty.group(1)
            if name.upper() in _IEC_INSTANCE_NAMES:
                issues.append(
                    SclLintIssue(
                        rule="IEC_INSTANCE_WITHOUT_HASH",
                        line=i,
                        message=f"IEC 实例 '{name}()' 空调用（缺少 IN/PT 等形参），且缺少 # 前缀",
                    )
                )

        for m_call in _IEC_CALL_WITHOUT_HASH_RE.finditer(code_part):
            name = m_call.group(1)
            if name.upper() in _IEC_INSTANCE_NAMES:
                before = code_part[: m_call.start()]
                if re.search(r":\s*$", before):
                    continue
                if re.search(r"#\w+\." + re.escape(name), code_part, re.IGNORECASE):
                    continue
                issues.append(
                    SclLintIssue(
                        rule="IEC_INSTANCE_WITHOUT_HASH",
                        line=i,
                        message=f"IEC 实例 '{name}' 调用缺少 # 前缀，应改为 #{name.lower()}(...)",
                    )
                )
    return issues


def _check_tsend_en_eno(flat_scl: str) -> list[SclLintIssue]:
    issues: list[SclLintIssue] = []
    for i, line in enumerate(flat_scl.split("\n"), 1):
        if not line.strip():
            continue
        for m in re.finditer(r"\(\s*([^()]*(?:\([^()]*\)[^()]*)*)\s*\)", line):
            params_block = m.group(1)
            for pm in _TSEND_EN_RE.finditer(params_block):
                issues.append(
                    SclLintIssue(
                        rule="TSEND_EN_ENO",
                        line=i,
                        message=f"调用中出现 {pm.group(0).strip()}，SCL 外部源不允许 EN/ENO 形参",
                    )
                )
    return issues


def _check_mb_client_in_scl(scl_code: str) -> list[SclLintIssue]:
    issues: list[SclLintIssue] = []
    for i, line in enumerate(scl_code.split("\n"), 1):
        code = line.split("//")[0]
        for _ in _MB_CLIENT_RE.finditer(code):
            issues.append(
                SclLintIssue(
                    rule="MB_CLIENT_IN_SCL",
                    line=i,
                    message=(
                        "外部源 SCL 中不允许 MB_CLIENT（导入时全引脚 Invalid data type），"
                        "请用 TSEND_C/TRCV_C 替代"
                    ),
                )
            )
    return issues


def _check_unpaired_block(scl_code: str) -> list[SclLintIssue]:
    stack: list[tuple[str, int]] = []
    for i, line in enumerate(scl_code.split("\n"), 1):
        code = line.split("//")[0]
        tokens = re.findall(
            r"\b(IF|CASE|FOR|WHILE|REPEAT|END_IF|END_CASE|END_FOR|END_WHILE|END_REPEAT)\b",
            code,
            re.IGNORECASE,
        )
        for token in tokens:
            upper = token.upper()
            if upper in _BLOCK_PAIRS:
                stack.append((upper, i))
            elif upper.startswith("END_"):
                expected_open: str | None = None
                for open_kw, close_kw in _BLOCK_PAIRS.items():
                    if close_kw == upper:
                        expected_open = open_kw
                        break
                if not stack:
                    return [
                        SclLintIssue(
                            rule="UNPAIRED_BLOCK",
                            line=i,
                            message=f"多余的 {upper}，没有对应开语句",
                        )
                    ]
                if stack[-1][0] != expected_open:
                    return [
                        SclLintIssue(
                            rule="UNPAIRED_BLOCK",
                            line=i,
                            message=(
                                f"{upper} 与 {stack[-1][0]}（第{stack[-1][1]}行）不匹配，"
                                f"期望 {_BLOCK_PAIRS.get(stack[-1][0], '?')}"
                            ),
                        )
                    ]
                stack.pop()

    if stack:
        top_kw, top_line = stack[-1]
        return [
            SclLintIssue(
                rule="UNPAIRED_BLOCK",
                line=top_line,
                message=f"{top_kw}（第{top_line}行）缺少对应的闭合 {_BLOCK_PAIRS.get(top_kw, '?')}",
            )
        ]
    return []


def _check_output_with_colon_eq(flat_scl: str) -> list[SclLintIssue]:
    issues: list[SclLintIssue] = []
    for i, line in enumerate(flat_scl.split("\n"), 1):
        if not line.strip():
            continue
        for m in re.finditer(r"\(\s*([^()]*(?:\([^()]*\)[^()]*)*)\s*\)", line):
            params_block = m.group(1)
            for pm in re.finditer(r"(?<![#\w])(\w+)\s*:=", params_block):
                if pm.group(1).upper() in _KNOWN_OUTPUT_PARAMS:
                    issues.append(
                        SclLintIssue(
                            rule="OUTPUT_WITH_COLON_EQ",
                            line=i,
                            message=f"Output 形参 '{pm.group(1)}' 误用 :=，应改为 =>",
                        )
                    )
    return issues


def lint_scl(scl_code: str) -> list[dict[str, Any]]:
    """校验 SCL 源代码并返回按行号排序的违规列表。"""
    if not scl_code or not scl_code.strip():
        return []

    cleaned = _strip_strings_and_comments(scl_code)
    flat = _flatten_function_calls(cleaned)

    issues: list[SclLintIssue] = []
    issues.extend(_check_no_string_len_in_var(cleaned))
    issues.extend(_check_iec_instance_without_hash(cleaned))
    issues.extend(_check_tsend_en_eno(flat))
    issues.extend(_check_mb_client_in_scl(cleaned))
    issues.extend(_check_unpaired_block(cleaned))
    issues.extend(_check_output_with_colon_eq(flat))

    issues.sort(key=lambda item: item.line)
    return [issue.to_dict() for issue in issues]
