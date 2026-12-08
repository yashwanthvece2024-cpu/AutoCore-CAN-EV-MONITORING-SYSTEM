"""Deterministic Classical CAN 2.0 encoder and decoder for AutoCore-CAN EV."""

import struct
from typing import Any, Dict

from config.can_protocol import (
    BMSStatus,
    CAN_ID_BMS_STATUS,
    CAN_ID_VCU_STATUS,
    CAN_MAX_DLC,
    CURRENT_SCALE,
    VCUState,
    VOLTAGE_SCALE,
)
from core.models import BMSTelemetry, CANFrame, VCUStatus

# <HhBBBB: uint16 LE voltage, int16 LE current, uint8 soc, status, counter, reserved
_BMS_STRUCT = struct.Struct("<HhBBBB")

# <BBHBBBB: uint8 state, flags, uint16 LE voltage, uint8 torque, bms_cnt, vcu_cnt, reserved
_VCU_STRUCT = struct.Struct("<BBHBBBB")


class CANProtocolError(ValueError):
    """Raised when a CAN frame violates length, range, or structural constraints."""


def encode_bms_frame(
    voltage_v: float,
    current_a: float,
    soc_pct: int,
    status: int,
    rolling_counter: int,
    reserved: int = 0,
    data_source: str = "SIMULATION",
) -> CANFrame:
    """Encode BMS telemetry into CAN ID 0x180 (8 bytes, little-endian)."""
    raw_voltage = int(round(voltage_v / VOLTAGE_SCALE))
    raw_current = int(round(current_a / CURRENT_SCALE))

    if not (0 <= raw_voltage <= 0xFFFF):
        raise CANProtocolError(f"Raw voltage {raw_voltage} out of uint16 bounds.")
    if not (-32768 <= raw_current <= 32767):
        raise CANProtocolError(f"Raw current {raw_current} out of int16 bounds.")
    if not (0 <= soc_pct <= 255):
        raise CANProtocolError(f"SOC byte {soc_pct} out of uint8 bounds.")
    if not (0 <= status <= 255):
        raise CANProtocolError(f"BMS status {status} out of uint8 bounds.")
    if not (0 <= rolling_counter <= 255):
        raise CANProtocolError(f"Rolling counter {rolling_counter} out of uint8 bounds.")

    payload = _BMS_STRUCT.pack(
        raw_voltage,
        raw_current,
        soc_pct,
        int(status),
        rolling_counter,
        reserved & 0xFF,
    )
    return CANFrame(
        arbitration_id=CAN_ID_BMS_STATUS,
        data=payload,
        direction="TX",
        data_source=data_source,
    )


def decode_bms_frame(frame: CANFrame) -> BMSTelemetry:
    """Decode CAN ID 0x180 into BMSTelemetry."""
    if frame.arbitration_id != CAN_ID_BMS_STATUS:
        raise CANProtocolError(
            f"Expected CAN ID 0x{CAN_ID_BMS_STATUS:03X}, got {frame.id_hex}"
        )
    if frame.dlc != CAN_MAX_DLC:
        raise CANProtocolError(f"Invalid DLC for 0x180: expected 8, got {frame.dlc}")

    raw_v, raw_i, soc, status_val, counter, _reserved = _BMS_STRUCT.unpack(frame.data)
    try:
        bms_status = BMSStatus(status_val)
    except ValueError:
        bms_status = BMSStatus.CRITICAL

    return BMSTelemetry(
        voltage_v=round(raw_v * VOLTAGE_SCALE, 1),
        current_a=round(raw_i * CURRENT_SCALE, 1),
        soc_pct=soc,
        status=bms_status,
        rolling_counter=counter,
        timestamp=frame.timestamp,
        data_source=frame.data_source,
    )


def encode_vcu_frame(
    state: int,
    active_fault_flags: int,
    last_accepted_voltage_v: float,
    simulated_torque_pct: int,
    last_accepted_bms_counter: int,
    vcu_rolling_counter: int,
    reserved: int = 0,
    data_source: str = "SIMULATION",
) -> CANFrame:
    """Encode VCU status into CAN ID 0x181 (8 bytes, little-endian)."""
    raw_voltage = int(round(last_accepted_voltage_v / VOLTAGE_SCALE))
    if not (0 <= raw_voltage <= 0xFFFF):
        raise CANProtocolError(f"Raw VCU voltage {raw_voltage} out of uint16 bounds.")

    payload = _VCU_STRUCT.pack(
        int(state) & 0xFF,
        active_fault_flags & 0xFF,
        raw_voltage,
        simulated_torque_pct & 0xFF,
        last_accepted_bms_counter & 0xFF,
        vcu_rolling_counter & 0xFF,
        reserved & 0xFF,
    )
    return CANFrame(
        arbitration_id=CAN_ID_VCU_STATUS,
        data=payload,
        direction="RX",
        data_source=data_source,
    )


def decode_vcu_frame(frame: CANFrame) -> VCUStatus:
    """Decode CAN ID 0x181 into VCUStatus."""
    if frame.arbitration_id != CAN_ID_VCU_STATUS:
        raise CANProtocolError(
            f"Expected CAN ID 0x{CAN_ID_VCU_STATUS:03X}, got {frame.id_hex}"
        )
    if frame.dlc != CAN_MAX_DLC:
        raise CANProtocolError(f"Invalid DLC for 0x181: expected 8, got {frame.dlc}")

    state_val, flags, raw_v, torque, bms_cnt, vcu_cnt, _reserved = _VCU_STRUCT.unpack(
        frame.data
    )
    try:
        vcu_state = VCUState(state_val)
    except ValueError:
        vcu_state = VCUState.SIMULATED_SAFE_STATE

    return VCUStatus(
        state=vcu_state,
        active_fault_flags=flags,
        last_accepted_voltage_v=round(raw_v * VOLTAGE_SCALE, 1),
        simulated_torque_pct=torque,
        last_accepted_bms_counter=bms_cnt,
        vcu_rolling_counter=vcu_cnt,
        timestamp=frame.timestamp,
        data_source=frame.data_source,
    )


def describe_frame(frame: CANFrame) -> Dict[str, Any]:
    """Return a human-readable summary for the Live CAN Monitor."""
    if frame.arbitration_id == CAN_ID_BMS_STATUS and frame.dlc == CAN_MAX_DLC:
        bms = decode_bms_frame(frame)
        return {
            "category": "BMS_TELEMETRY",
            "description": (
                f"BMS: {bms.voltage_v:.1f} V | {bms.current_a:.1f} A | "
                f"SOC {bms.soc_pct}% | Cnt {bms.rolling_counter}"
            ),
        }
    if frame.arbitration_id == CAN_ID_VCU_STATUS and frame.dlc == CAN_MAX_DLC:
        vcu = decode_vcu_frame(frame)
        return {
            "category": "VCU_STATUS",
            "description": (
                f"VCU: {vcu.state.name} | Flags 0x{vcu.active_fault_flags:02X} | "
                f"AccV {vcu.last_accepted_voltage_v:.1f} V | Trq {vcu.simulated_torque_pct}%"
            ),
        }
    return {
        "category": "OTHER_OR_UNKNOWN",
        "description": f"ID {frame.id_hex} | DLC {frame.dlc} | Raw: {frame.payload_hex}",
    }