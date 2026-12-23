"""Unit tests for ISO-TP framing, UDS diagnostic subset, and locked 0x180 decoder vector."""

import pytest

from communication.can_decoder import decode_bms_frame, encode_bms_frame
from communication.mock_transport import MockTransport
from config.can_protocol import BMSStatus, CAN_ID_BMS_STATUS
from core.event_manager import EventManager
from core.models import CANFrame
from diagnostics.isotp import ISOTPError, decode_single_frame, encode_single_frame
from diagnostics.uds_client import UDSClient


def test_locked_0x180_reference_vector():
    """Exact protocol vector: 372.4V, 48.2A, 82%, NORMAL, Cnt 142 -> 8C 0E E2 01 52 00 8E 00."""
    expected_bytes = bytes.fromhex("8C 0E E2 01 52 00 8E 00")
    frame = encode_bms_frame(
        voltage_v=372.4,
        current_a=48.2,
        soc_pct=82,
        status=BMSStatus.NORMAL,
        rolling_counter=142,
    )
    assert frame.data == expected_bytes

    decoded = decode_bms_frame(CANFrame(arbitration_id=CAN_ID_BMS_STATUS, data=expected_bytes))
    assert decoded.voltage_v == 372.4
    assert decoded.current_a == 48.2
    assert decoded.soc_pct == 82
    assert decoded.status == BMSStatus.NORMAL
    assert decoded.rolling_counter == 142


def test_isotp_single_frame_roundtrip_and_bounds():
    framed = encode_single_frame(bytes([0x22, 0xF1, 0x02]))
    assert len(framed) == 8
    assert framed[:4] == bytes([0x03, 0x22, 0xF1, 0x02])
    sf_len, payload = decode_single_frame(framed)
    assert sf_len == 3
    assert payload == bytes([0x22, 0xF1, 0x02])

    with pytest.raises(ISOTPError):
        encode_single_frame(bytes(8))


def test_uds_session_control_and_did_read_in_simulation():
    t = MockTransport(seed=42)
    t.connect()
    em = EventManager(t)
    em.tick(now=1000.0)
    client = UDSClient(em)

    r_sess = client.send_request(0x10, 0x03)
    assert r_sess.positive is True
    assert r_sess.status_label == "OK (0x50)"

    r_v = client.send_request(0x22, 0xF102)
    assert r_v.positive is True
    assert "Last Accepted Voltage" in r_v.decoded_summary

    r_bad = client.send_request(0x22, 0xF199)
    assert r_bad.positive is False
    assert r_bad.status_label == "NRC 0x31"


def test_uds_read_dtc_reports_active_fault():
    t = MockTransport(seed=42)
    t.connect()
    em = EventManager(t)
    em.tick(now=1000.0)
    em.set_fault_mode("INVALID_VOLTAGE")
    em.tick(now=1000.1)

    client = UDSClient(em)
    r_dtc = client.send_request(0x19, 0x02)
    assert r_dtc.positive is True
    assert "C00102" in r_dtc.decoded_summary