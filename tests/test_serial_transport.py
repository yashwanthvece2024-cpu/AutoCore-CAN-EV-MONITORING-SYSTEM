"""Unit tests for SerialTransport 8-step verification, health parsing, and mode isolation."""

from communication.mock_transport import MockTransport
from communication.serial_transport import (
    SerialPortInfo,
    SerialTransport,
    select_preferred_serial_port,
)
from config.can_protocol import VCUState
from config.settings import MODE_HARDWARE, SERIAL_PROTOCOL_VERSION
from core.event_manager import EventManager


def test_disconnected_serial_never_fabricates_frames():
    st_t = SerialTransport(port="COM99")
    assert st_t.mode == MODE_HARDWARE
    assert st_t.is_connected() is False
    assert st_t.get_link_status_label() == "DISCONNECTED"
    batch = st_t.poll_events()
    assert len(batch.frames) == 0
    assert batch.bms_telemetry is None
    assert batch.vcu_status is None
    assert len(batch.errors) == 1


def test_switching_from_simulation_to_hardware_clears_stale_values():
    sim = MockTransport(seed=42)
    sim.connect()
    em = EventManager(sim)
    em.tick(now=1000.0)
    assert em.latest_bms is not None
    assert em.latest_vcu is not None

    hw = SerialTransport(port="COM4")
    em.switch_transport(hw)
    assert em.latest_bms is None
    assert em.latest_vcu is None
    assert len(em.can_frames) == 0


def test_jsonl_hello_can_and_health_records_decode_accurately():
    st_t = SerialTransport(port="COM4")
    st_t._parse_jsonl_record('{"type":"HELLO","fw":"ESP32-BMS-v1","proto":"1.0","can_ok":true}')
    assert st_t.esp32_firmware_id == "ESP32-BMS-v1"
    assert st_t.protocol_version_seen == SERIAL_PROTOCOL_VERSION
    assert st_t.can_initialized is True

    st_t._parse_jsonl_record('{"type":"HEALTH","tec":2,"rec":1,"bus_state":"ERROR_ACTIVE","fifo_overrun":0}')
    assert st_t.can_tec == 2
    assert st_t.can_rec == 1
    assert st_t.can_bus_state == "ERROR_ACTIVE"
    assert st_t.can_fifo_overruns == 0

    # 0x181: NORMAL(1), flags=0, voltage=370.0V (74 0E), torque=65% (41), bms_cnt=17 (11), vcu_cnt=1
    st_t._parse_jsonl_record('{"type":"CAN","id":"0x181","dir":"RX","data":"01 00 74 0E 41 11 01 00"}')
    # 0x180: voltage=370.0V (74 0E), current=64.0A (80 02), soc=82% (52), status=0, cnt=17 (11)
    st_t._parse_jsonl_record('{"type":"CAN","id":"0x180","dir":"TX","data":"74 0E 80 02 52 00 11 00"}')
    assert st_t.stm32_responding is True
    assert st_t.bms_vcu_loop_ok is True

    first_batch = st_t._drain_batch()
    assert len(first_batch.frames) == 2
    assert first_batch.bms_telemetry is not None
    assert first_batch.bms_telemetry.voltage_v == 370.0
    assert first_batch.bms_telemetry.current_a == 64.0
    assert first_batch.bms_telemetry.soc_pct == 82
    assert first_batch.vcu_status is not None
    assert first_batch.vcu_status.state == VCUState.NORMAL
    assert first_batch.vcu_status.last_accepted_voltage_v == 370.0
    assert first_batch.vcu_status.last_accepted_current_a is None
    assert first_batch.vcu_status.last_accepted_soc_pct is None

    # Second drain with no new frames must NOT duplicate stale telemetry
    second_batch = st_t._drain_batch()
    assert len(second_batch.frames) == 0
    assert second_batch.bms_telemetry is None
    assert second_batch.vcu_status is None


def test_esp32_startup_banner_is_informational_not_a_json_parse_error():
    st_t = SerialTransport(port="COM4")
    st_t._parse_jsonl_record("ESP-ROM:esp32-2020-boot-log")
    assert st_t.serial_parse_errors == 0
    assert any("SERIAL INFO" in line for line in st_t.connection_logs)

def test_auto_port_selection_prefers_ch9102_and_ignores_bluetooth():
    ports = [
        SerialPortInfo("COM3", "Standard Serial over Bluetooth link", "BTHENUM\\..."),
        SerialPortInfo("COM4", "Standard Serial over Bluetooth link", "BTHENUM\\..."),
        SerialPortInfo("COM5", "USB-Enhanced-SERIAL CH9102", "USB VID:PID=1A86:55D4"),
    ]
    selected = select_preferred_serial_port(ports)
    assert selected is not None
    assert selected.device == "COM5"


def test_auto_port_selection_does_not_guess_between_unknown_devices():
    ports = [
        SerialPortInfo("COM5", "USB Serial Device", "USB\\UNKNOWN_A"),
        SerialPortInfo("COM6", "USB Serial Device", "USB\\UNKNOWN_B"),
    ]
    assert select_preferred_serial_port(ports) is None


def test_summary_firmware_can_path_gate_is_consistent_without_protocol_v1(monkeypatch):
    from types import SimpleNamespace
    import communication.serial_transport as transport_module

    st_t = SerialTransport(port="COM5")
    st_t._ser = SimpleNamespace(is_open=True)
    st_t._port_alive = True
    monkeypatch.setattr(
        transport_module,
        "discover_serial_ports",
        lambda: [SerialPortInfo("COM5", "USB-Enhanced-SERIAL CH9102", "USB VID:PID=1A86:55D4")],
    )

    st_t._parse_jsonl_record(
        '{"mode":"n","link":1,"v":372.4,"i":48.2,"soc":82,"bms":0,'
        '"cnt":34,"tx":455,"txok":455,"rx":461,"txfail":0,"txfailed":0,'
        '"buserr":0,"tec":0,"state":1,"flags":0,"av":372.4,"torque":50,'
        '"acnt":33,"vcnt":116}'
    )

    gates = st_t.get_link_verification_steps()
    assert len(gates) == 8
    assert gates[2]["passed"] is True  # Summary telemetry recognized
    assert gates[3]["passed"] is False  # Firmware does not advertise protocol v1.0
    assert gates[4]["passed"] is True  # ESP32 TX-success evidence
    assert gates[5]["passed"] is True  # BMS summary fields
    assert gates[6]["passed"] is True  # ESP32 reports recent VCU response
    assert gates[7]["passed"] is True  # CAN data path confirmed independently
    assert st_t.is_end_to_end_verified() is True
    assert st_t.get_link_status_label() == "CAN PATH VERIFIED (SUMMARY)"
    assert len(st_t._rx_frames) == 0  # Summary parsing must not invent raw CAN frames


def test_summary_firmware_retains_monitor_history_without_fabricating_raw_frames():
    st_t = SerialTransport(port="COM5")
    st_t._parse_jsonl_record(
        '{"mode":"n","link":1,"v":372.4,"i":48.2,"soc":82,"bms":0,'
        '"cnt":34,"tx":455,"txok":455,"rx":461,"txfail":0,"txfailed":0,'
        '"buserr":0,"tec":0,"state":1,"flags":0,"av":372.4,"torque":50,'
        '"acnt":33,"vcnt":116}'
    )
    st_t._parse_jsonl_record(
        '{"mode":"v","link":0,"v":500.0,"i":48.2,"soc":82,"bms":0,'
        '"cnt":35,"tx":456,"txok":456,"rx":461,"txfail":0,"txfailed":0,'
        '"buserr":0,"tec":0,"state":3,"flags":2,"av":0.0,"torque":0,'
        '"acnt":33,"vcnt":116}'
    )

    records = st_t.get_summary_history(limit=10)
    assert len(records) == 2
    assert records[0]["voltage_v"] == 372.4
    assert records[0]["rx_count"] == 461
    assert records[1]["mode"] == "v"
    assert records[1]["voltage_v"] == 500.0
    assert records[1]["vcu_state"] == "SIMULATED_SAFE_STATE"
    assert len(st_t._rx_frames) == 0
