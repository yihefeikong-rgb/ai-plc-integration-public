"""三菱 MC 协议（MELSEC 3E Binary）单元测试（迁移自 mitsubishi-mcp/test_mc_protocol.py）。"""

from __future__ import annotations

import struct

import pytest

from plc_runtime_mcp.drivers import (
    DEVICE_CODES,
    MCFrameError,
    build_read_request,
    build_write_request,
    is_bit_device,
    parse_mc_device,
    parse_read_response,
    parse_write_response,
)
from plc_runtime_mcp.simulators import MelsecSimulator


def _make_resp_header(end_code: int = 0, data_len: int = 2) -> bytes:
    return struct.pack(
        "<HBBHBHH", 0xD000, 0x00, 0xFF, 0x03FF, 0x00, data_len, end_code
    )


def test_parse_device_fx_octal_and_q_hex() -> None:
    assert parse_mc_device("D100") == (0xA8, 100)
    assert parse_mc_device("X10", series="FX") == (0x9C, 0o10)
    assert parse_mc_device("Y20", series="FX") == (0x9D, 0o20)
    assert parse_mc_device("X10", series="Q") == (0x9C, 0x10)

    with pytest.raises(MCFrameError, match="八进制"):
        parse_mc_device("X8", series="FX")
    with pytest.raises(MCFrameError, match="不支持的设备类型"):
        parse_mc_device("Q100")

    for dev_name, expected_code in DEVICE_CODES.items():
        code, _ = parse_mc_device(f"{dev_name}0")
        assert code == expected_code


def test_bit_vs_word_classification() -> None:
    assert is_bit_device("M100") is True
    assert is_bit_device("X10") is True
    assert is_bit_device("T0") is True
    assert is_bit_device("D100") is False
    assert is_bit_device("TN0") is False


def test_build_and_parse_roundtrip_via_simulator() -> None:
    sim = MelsecSimulator()

    w_req = build_write_request("D200", 1234)
    assert len(w_req) == 23
    assert parse_write_response(sim.handle_frame(w_req)) is True

    r_req = build_read_request("D200", 1)
    assert len(r_req) == 21
    assert parse_read_response(sim.handle_frame(r_req), "D200") == [1234]

    b_w_req = build_write_request("M10", 1)
    assert len(b_w_req) == 22
    assert parse_write_response(sim.handle_frame(b_w_req)) is True
    b_r_req = build_read_request("M10", 1)
    assert parse_read_response(sim.handle_frame(b_r_req), "M10")[0] == 1


def test_x_input_write_and_out_of_range_rejected() -> None:
    with pytest.raises(MCFrameError, match="只读"):
        build_write_request("X0", 1)
    with pytest.raises(MCFrameError, match="16 位范围"):
        build_write_request("D100", 0x1FFFF)
    with pytest.raises(MCFrameError, match="错误码"):
        parse_read_response(_make_resp_header(end_code=0x05C0, data_len=2), "D100")
    with pytest.raises(MCFrameError, match="过短"):
        parse_write_response(b"\x00\x00")
