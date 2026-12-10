"""Acceptance tests for ECUValidationEngine and FaultTraceRecord."""

import pytest

from communication.mock_transport import MockTransport
from config.can_protocol import FaultFlag, VCUState
from core.event_manager import EventManager
from core.validation import ECUValidationEngine, SCENARIO_SPECS, evaluate_evidence


@pytest.mark.parametrize("scenario_key", list(SCENARIO_SPECS.keys()))
def test_all_nine_ecu_validation_scenarios_pass_in_simulation(scenario_key):
    transport = MockTransport(seed=42)
    transport.connect()
    em = EventManager(transport)
    engine = ECUValidationEngine(em)

    trace = engine.run_scenario(scenario_key, sim_start_clock_s=1000.0)

    assert trace.passed is True, f"{scenario_key} failed: {trace.verdict_reason}"
    assert trace.data_source == "SIMULATION"
    assert len(trace.events) >= 3
    assert len(trace.associated_can_frames) >= 1

    if scenario_key != "NORMAL":
        assert trace.detection_latency_ms is not None
        assert trace.detection_latency_ms >= 0.0

    if scenario_key == "RECOVERY":
        assert trace.recovery_time_ms is not None
        assert trace.recovery_time_ms > 0.0
        assert "C00101" in trace.observed_dtcs
        assert trace.observed_vcu_state == VCUState.NORMAL.name


def test_disconnected_transport_returns_honest_fail():
    transport = MockTransport(seed=42)
    em = EventManager(transport)  # Not connected
    engine = ECUValidationEngine(em)

    trace = engine.run_scenario("TIMEOUT", sim_start_clock_s=1000.0)
    assert trace.passed is False
    assert "disconnected" in trace.verdict_reason.lower()


def test_evaluator_never_marks_pass_without_observed_dtc_and_state():
    spec = SCENARIO_SPECS["INVALID_VOLTAGE"]
    # Simulate a controller that stayed NORMAL and missed C00102
    passed, reason = evaluate_evidence(
        spec=spec,
        observed_vcu_state=VCUState.NORMAL,
        observed_fault_flags=int(FaultFlag.NONE),
        observed_active_dtcs=[],
        observed_historical_dtcs=[],
        fault_detected_during_run=False,
        recovered_to_normal=False,
    )
    assert passed is False
    assert "C00102" in reason
    assert "SIMULATED_SAFE_STATE" in reason


def test_trace_serializes_to_valid_json():
    transport = MockTransport(seed=42)
    transport.connect()
    em = EventManager(transport)
    engine = ECUValidationEngine(em)

    trace = engine.run_scenario("FLOOD", sim_start_clock_s=2000.0)
    payload = trace.to_json()
    assert '"scenario_name": "FLOOD"' in payload
    assert '"C00105"' in payload