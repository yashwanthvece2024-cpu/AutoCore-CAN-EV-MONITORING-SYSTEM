"""Comprehensive Phase 1 acceptance tests for MockTransport and EventManager."""

from communication.mock_transport import MockTransport
from config.can_protocol import FaultFlag, VCUState
from config.settings import MODE_SIMULATION
from core.event_manager import EventManager


def _boot_nominal(em: EventManager, start_t: float = 1000.0, steps: int = 3) -> float:
    t = start_t
    for _ in range(steps):
        em.tick(now=t)
        t += 0.1
    return t


def test_connection_lifecycle():
    transport = MockTransport()
    assert transport.mode == MODE_SIMULATION
    assert not transport.is_connected()

    batch = transport.poll_events(now=1000.0)
    assert len(batch.errors) == 1

    assert transport.connect() is True
    assert transport.is_connected() is True
    transport.disconnect()
    assert transport.is_connected() is False


def test_normal_operation():
    transport = MockTransport()
    transport.connect()
    em = EventManager(transport)

    _boot_nominal(em, steps=3)
    assert em.latest_bms is not None
    assert em.latest_vcu is not None
    assert em.latest_vcu.state == VCUState.NORMAL
    assert em.latest_vcu.active_fault_flags == 0
    assert em.latest_vcu.simulated_torque_pct == 65
    assert len(em.dtc_manager.get_active_dtcs()) == 0


def test_timeout_safe_state_and_recovery():
    transport = MockTransport()
    transport.connect()
    em = EventManager(transport)

    t = _boot_nominal(em, steps=3)
    assert em.set_fault_mode("TIMEOUT") is True

    # Advance > 500 ms without BMS frames
    for _ in range(6):
        em.tick(now=t)
        t += 0.1

    assert em.latest_vcu is not None
    assert em.latest_vcu.state == VCUState.SIMULATED_SAFE_STATE
    assert em.latest_vcu.simulated_torque_pct == 0
    assert any(d.code == "C00101" for d in em.dtc_manager.get_active_dtcs())

    # Recover back to NORMAL
    assert em.set_fault_mode("NORMAL") is True
    for _ in range(5):
        em.tick(now=t)
        t += 0.1

    assert em.latest_vcu.state == VCUState.NORMAL
    assert len(em.dtc_manager.get_active_dtcs()) == 0


def test_invalid_voltage_does_not_overwrite_vcu_accepted_value():
    transport = MockTransport()
    transport.connect()
    em = EventManager(transport)

    t = _boot_nominal(em, steps=3)
    assert em.latest_vcu is not None
    last_good_v = em.latest_vcu.last_accepted_voltage_v

    assert em.set_fault_mode("INVALID_VOLTAGE") is True
    em.tick(now=t)

    assert em.latest_bms is not None
    assert em.latest_bms.voltage_v == 465.0
    # VCU must retain last valid voltage and enter safe state
    assert em.latest_vcu.last_accepted_voltage_v == last_good_v
    assert em.latest_vcu.state == VCUState.SIMULATED_SAFE_STATE
    assert any(d.code == "C00102" for d in em.dtc_manager.get_active_dtcs())


def test_invalid_soc_sets_warning_and_preserves_accepted_soc():
    transport = MockTransport()
    transport.connect()
    em = EventManager(transport)

    t = _boot_nominal(em, steps=3)
    assert em.latest_vcu is not None
    last_good_soc = em.latest_vcu.last_accepted_soc_pct

    assert em.set_fault_mode("INVALID_SOC") is True
    em.tick(now=t)

    assert em.latest_bms is not None and em.latest_bms.soc_pct == 125
    assert em.latest_vcu.last_accepted_soc_pct == last_good_soc
    assert em.latest_vcu.state == VCUState.WARNING
    assert bool(em.latest_vcu.active_fault_flags & int(FaultFlag.INVALID_SOC))


def test_repeat_counter_triggers_c00103():
    transport = MockTransport()
    transport.connect()
    em = EventManager(transport)

    t = _boot_nominal(em, steps=3)
    assert em.set_fault_mode("REPEAT_COUNTER") is True
    em.tick(now=t)
    em.tick(now=t + 0.1)

    assert any(d.code == "C00103" for d in em.dtc_manager.get_active_dtcs())


def test_unknown_id_triggers_c00104():
    transport = MockTransport()
    transport.connect()
    em = EventManager(transport)

    t = _boot_nominal(em, steps=2)
    assert em.set_fault_mode("UNKNOWN_ID") is True
    em.tick(now=t)

    assert any(d.code == "C00104" for d in em.dtc_manager.get_active_dtcs())


def test_flood_triggers_c00105_and_safe_state():
    transport = MockTransport()
    transport.connect()
    em = EventManager(transport)

    t = _boot_nominal(em, steps=2)
    assert em.set_fault_mode("FLOOD") is True
    em.tick(now=t)

    assert em.latest_vcu is not None
    assert em.latest_vcu.state == VCUState.SIMULATED_SAFE_STATE
    assert any(d.code == "C00105" for d in em.dtc_manager.get_active_dtcs())


def test_stale_sequence_triggers_c00106():
    transport = MockTransport()
    transport.connect()
    em = EventManager(transport)

    t = _boot_nominal(em, steps=2)
    assert em.set_fault_mode("STALE_SEQUENCE") is True
    em.tick(now=t)
    em.tick(now=t + 0.1)

    assert any(d.code == "C00106" for d in em.dtc_manager.get_active_dtcs())