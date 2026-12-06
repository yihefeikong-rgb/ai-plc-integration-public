"""多协议 PLC 驱动层（S7 / OPC UA / Modbus / MELSEC / PLCSIM / Factory I/O）。"""

from plc_runtime_mcp.drivers.base import ProbeResult, ProtocolDriver, TagReadResult
from plc_runtime_mcp.drivers.factory_io import FactoryIoDriver
from plc_runtime_mcp.drivers.melsec import (
    DEVICE_CODES,
    MCFrameError,
    MelsecDriver,
    build_read_request,
    build_write_request,
    is_bit_device,
    parse_mc_device,
    parse_read_response,
    parse_write_response,
)
from plc_runtime_mcp.drivers.modbus import (
    ModbusDriver,
    parse_modbus_address,
    validate_modbus_write_value,
)
from plc_runtime_mcp.drivers.opcua import (
    OpcUaDriver,
    is_opcua_node_id,
    node_id_to_tag_name,
)
from plc_runtime_mcp.drivers.plcsim import (
    PlcsimBackend,
    PlcsimDriver,
    PlcsimInstanceStatus,
    SimulatorPlcsimBackend,
    WindowsPlcsimBackend,
)
from plc_runtime_mcp.drivers.s7 import (
    S7Driver,
    canonicalize_s7_address,
    parse_s7_address,
    parse_s7_write_value,
    s7_address_value_type,
)

__all__ = [
    "DEVICE_CODES",
    "FactoryIoDriver",
    "MCFrameError",
    "MelsecDriver",
    "ModbusDriver",
    "OpcUaDriver",
    "PlcsimBackend",
    "PlcsimDriver",
    "PlcsimInstanceStatus",
    "ProbeResult",
    "ProtocolDriver",
    "S7Driver",
    "SimulatorPlcsimBackend",
    "TagReadResult",
    "WindowsPlcsimBackend",
    "build_read_request",
    "build_write_request",
    "canonicalize_s7_address",
    "is_bit_device",
    "is_opcua_node_id",
    "node_id_to_tag_name",
    "parse_mc_device",
    "parse_modbus_address",
    "parse_read_response",
    "parse_s7_address",
    "parse_s7_write_value",
    "parse_write_response",
    "s7_address_value_type",
    "validate_modbus_write_value",
]
