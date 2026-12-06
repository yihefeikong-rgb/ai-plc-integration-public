"""SCL 静态检查器全部 6 条规则与假阳性免疫测试。"""

from __future__ import annotations

from plc_runtime_mcp.linters import lint_scl


def test_clean_scl_passes_with_zero_issues() -> None:
    clean = """
FUNCTION_BLOCK "MotorControl"
VAR_INPUT
    iStart : Bool;
    iStop : Bool;
    iName : String;
END_VAR
VAR
    #tonDelay : TON_TIME;
END_VAR
BEGIN
    #tonDelay(IN := #iStart, PT := T#5S, Q => #oRun);
    IF #iStop THEN
        #oRun := FALSE;
    END_IF;
END_FUNCTION_BLOCK
"""
    assert lint_scl(clean) == []


def test_detects_all_six_rules() -> None:
    bad = """
FUNCTION_BLOCK "BadBlock"
VAR_INPUT
    sMsg : String[32];
END_VAR
BEGIN
    TON(IN := TRUE, PT := T#1S);
    #send(
        REQ := TRUE,
        EN := TRUE,
        DONE := #bDone
    );
    #mb : MB_CLIENT;
    IF #bDone THEN
        #x := 1;
END_FUNCTION_BLOCK
"""
    issues = lint_scl(bad)
    rules = {str(item["rule"]) for item in issues}
    assert "NO_STRING_LEN_IN_VAR" in rules
    assert "IEC_INSTANCE_WITHOUT_HASH" in rules
    assert "TSEND_EN_ENO" in rules
    assert "OUTPUT_WITH_COLON_EQ" in rules
    assert "MB_CLIENT_IN_SCL" in rules
    assert "UNPAIRED_BLOCK" in rules


def test_ignores_keywords_inside_comments_and_strings() -> None:
    code = """
// MB_CLIENT and String[20] in line comment
(* TON(IN := TRUE) and IF without END_IF in block comment *)
VAR
    sInfo : String := 'MB_CLIENT EN := TRUE DONE := FALSE';
END_VAR
"""
    assert lint_scl(code) == []
