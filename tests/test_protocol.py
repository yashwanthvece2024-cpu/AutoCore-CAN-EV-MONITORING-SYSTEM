"""Unit tests for the locked Classical CAN 2.0 protocol specification."""

import pytest
from config.can_protocol import (
    BMSStatus,
    CAN_ID_BMS_STATUS,
    CAN_ID_VCU_STATUS,
    VCUState,
)
from communication.can_decoder import (
    CANProtocolError,
    decode_bms_frame,
    decode_vcu_frame,
    encode_bms_frame,
    encode_vcu_frame,
)
from core.models import CANFrame


def test_bms_encode_decode_nominal():
    frame = encode_bms_frame(
        voltage_v=370.0,
        current_a=64.0,
        soc_pct=82,
        status=BMSStatus.NORMAL,
        rolling_counter=17,
    )
    assert frame.arbitration_id == CAN_ID_BMS_STATUS
    assert frame.dlc == 8
    # 370.0 V -> 3700 = 0x0E74 -> LE bytes: 0x74, 0x0E
    assert frame.data[0] == 0x74
    assert frame.data[1] == 0x0E

    decoded = decode_bms_frame(frame)
    assert decoded.voltage_v == 370.0
    assert decoded.current_a == 64.0
    assert decoded.soc_pct == 82
    assert decoded.status == BMSStatus.NORMAL
    assert decoded.rolling_counter == 17


def test_bms_negative_current_regen():
    frame = encode_bms_frame(
        voltage_v=385.5,
        current_a=-42.3,
        soc_pct=75,
        status=BMSStatus.NORMAL,
        rolling_counter=255,
    )
    decoded = decode_bms_frame(frame)
    assert decoded.voltage_v == 385.5
    assert decoded.current_a == -42.3
    assert decoded.rolling_counter == 255


def test_vcu_encode_decode_safe_state():
    frame = encode_vcu_frame(
        state=VCUState.SIMULATED_SAFE_STATE,
        active_fault_flags=0x03,
        last_accepted_voltage_v=370.0,
        simulated_torque_pct=0,
        last_accepted_bms_counter=17,
        vcu_rolling_counter=9,
    )
    assert frame.arbitration_id == CAN_ID_VCU_STATUS
    assert frame.dlc == 8

    decoded = decode_vcu_frame(frame)
    assert decoded.state == VCUState.SIMULATED_SAFE_STATE
    assert decoded.active_fault_flags == 0x03
    assert decoded.last_accepted_voltage_v == 370.0
    assert decoded.simulated_torque_pct == 0
    assert decoded.last_accepted_bms_counter == 17
    assert decoded.vcu_rolling_counter == 9


def test_invalid_dlc_raises_protocol_error():
    bad_frame = CANFrame(arbitration_id=CAN_ID_BMS_STATUS, data=b"\x01\x02\x03")
    with pytest.raises(CANProtocolError):
        decode_bms_frame(bad_frame)