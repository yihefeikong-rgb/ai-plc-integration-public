"""PreWriteChecker / ShadowSimulator 静态安全、变化率与历史基线防污染测试。"""

from __future__ import annotations

import pytest

from plc_runtime_mcp.safety import PreWriteChecker


@pytest.mark.asyncio
async def test_shadow_rejects_forbidden_bounds_and_nan() -> None:
    checker = PreWriteChecker()
    assert (await checker.simulate_write("DB1.ESTOP", True)).safe is False
    assert (await checker.simulate_write("DB2.Val", 2_000_000)).safe is False
    assert (await checker.simulate_write("DB2.Val", "1e9")).safe is False
    assert (await checker.simulate_write("DB2.Val", float("nan"))).safe is False


@pytest.mark.asyncio
async def test_rejected_write_does_not_pollute_history_baseline() -> None:
    checker = PreWriteChecker()
    assert (await checker.simulate_write("DB1.Speed", 100)).safe is True

    # 跳变 >10x 被拒，不得写入历史基线
    rejected = await checker.simulate_write("DB1.Speed", 5000)
    assert rejected.safe is False
    assert "跳变过大" in rejected.reason

    # 随后的合法小幅调整仍基于 100 计算，应通过
    ok_again = await checker.simulate_write("DB1.Speed", 150)
    assert ok_again.safe is True
