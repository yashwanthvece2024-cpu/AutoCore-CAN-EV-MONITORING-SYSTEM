"""Automotive ECU Communication Fault Verification Engine for AutoCore-CAN EV."""

from dataclasses import dataclass
import time
from typing import Dict, List, Optional
import uuid

from config.can_protocol import FaultFlag, VCUState
from config.settings import MODE_SIMULATION
from core.event_manager import EventManager
from core.traceability import FaultTraceRecord


@dataclass(frozen=True)
class FaultScenarioSpec:
    """Authoritative specification for each automotive ECU validation scenario."""
    key: str
    title: str
    description: str
    simulates: str
    injector_device: str
    expected_vcu_state: VCUState
    expected_dtc: Optional[str]
    expected_fault_flag: FaultFlag
    max_steps: int = 8
    step_dt_s: float = 0.1
    verify_recovery: bool = False


SCENARIO_SPECS: Dict[str, FaultScenarioSpec] = {
    "NORMAL": FaultScenarioSpec(
        key="NORMAL",
        title="1. Normal Operation",
        description="Nominal 100 ms BMS-to-VCU CAN exchange within configured EV limits.",
        simulates="Healthy EV CAN communication between ESP32 BMS and STM32 VCU.",
        injector_device="ESP32_BMS",
        expected_vcu_state=VCUState.NORMAL,
        expected_dtc=None,
        expected_fault_flag=FaultFlag.NONE,
        max_steps=4,
    ),
    "TIMEOUT": FaultScenarioSpec(
        key="TIMEOUT",
        title="2. BMS Communication Timeout",
        description="Suppresses CAN ID 0x180 frames beyond the 500 ms VCU timeout threshold.",
        simulates="Disconnected BMS node, transceiver failure, or bus interruption.",
        injector_device="ESP32_BMS",
        expected_vcu_state=VCUState.SIMULATED_SAFE_STATE,
        expected_dtc="C00101",
        expected_fault_flag=FaultFlag.BMS_TIMEOUT,
        max_steps=8,
    ),
    "INVALID_VOLTAGE": FaultScenarioSpec(
        key="INVALID_VOLTAGE",
        title="3. Invalid Battery Voltage",
        description="Transmits synthetic battery voltage (465.0 V) outside configured 250–420 V range.",
        simulates="Corrupted BMS voltage measurement or out-of-range pack telemetry.",
        injector_device="ESP32_BMS",
        expected_vcu_state=VCUState.SIMULATED_SAFE_STATE,
        expected_dtc="C00102",
        expected_fault_flag=FaultFlag.INVALID_VOLTAGE,
        max_steps=4,
    ),
    "INVALID_SOC": FaultScenarioSpec(
        key="INVALID_SOC",
        title="4. Invalid State of Charge (SOC)",
        description="Transmits synthetic SOC (125%) outside valid 0–100% range [VERIFY DTC mapping].",
        simulates="Invalid SOC byte encoding or BMS telemetry corruption.",
        injector_device="ESP32_BMS",
        expected_vcu_state=VCUState.WARNING,
        expected_dtc=None,  # [VERIFY DEC-002: C00107 proposed]
        expected_fault_flag=FaultFlag.INVALID_SOC,
        max_steps=4,
    ),
    "REPEAT_COUNTER": FaultScenarioSpec(
        key="REPEAT_COUNTER",
        title="5. Rolling-Counter Mismatch",
        description="Freezes the 0x180 Byte 6 rolling counter while battery signals continue updating.",
        simulates="Stuck message counter or faulty BMS freshness logic.",
        injector_device="ESP32_BMS",
        expected_vcu_state=VCUState.WARNING,
        expected_dtc="C00103",
        expected_fault_flag=FaultFlag.ROLLING_COUNTER,
        max_steps=4,
    ),
    "UNKNOWN_ID": FaultScenarioSpec(
        key="UNKNOWN_ID",
        title="6. Unknown CAN Identifier",
        description="Injects unauthorized standard 11-bit CAN ID 0x299 onto the bus.",
        simulates="Unexpected ECU traffic or unauthorized CAN frame injection.",
        injector_device="ESP32_BMS",
        expected_vcu_state=VCUState.WARNING,
        expected_dtc="C00104",
        expected_fault_flag=FaultFlag.UNKNOWN_CAN_ID,
        max_steps=4,
    ),
    "FLOOD": FaultScenarioSpec(
        key="FLOOD",
        title="7. Abnormal Message Frequency / Flooding",
        description="Sends rapid 0x180 bursts (<35 ms spacing) exceeding nominal 100 ms rate.",
        simulates="Runaway CAN transmitter or flooding-like bus congestion.",
        injector_device="ESP32_BMS",
        expected_vcu_state=VCUState.SIMULATED_SAFE_STATE,
        expected_dtc="C00105",
        expected_fault_flag=FaultFlag.ABNORMAL_FREQ,
        max_steps=4,
    ),
    "STALE_SEQUENCE": FaultScenarioSpec(
        key="STALE_SEQUENCE",
        title="8. Repeated / Stale Message Sequence",
        description="Replays identical 8-byte 0x180 payloads continuously.",
        simulates="Frozen BMS buffer or replay of stale battery telemetry.",
        injector_device="ESP32_BMS",
        expected_vcu_state=VCUState.WARNING,
        expected_dtc="C00106",
        expected_fault_flag=FaultFlag.STALE_SEQUENCE,
        max_steps=4,
    ),
    "RECOVERY": FaultScenarioSpec(
        key="RECOVERY",
        title="9. Communication Recovery",
        description="Injects BMS timeout into safe state, then restores nominal 100 ms traffic to verify recovery.",
        simulates="Transient CAN fault cleared and verified recovery to NORMAL operation.",
        injector_device="ESP32_BMS",
        expected_vcu_state=VCUState.NORMAL,
        expected_dtc="C00101",
        expected_fault_flag=FaultFlag.NONE,
        max_steps=8,
        verify_recovery=True,
    ),
}


def evaluate_evidence(
    spec: FaultScenarioSpec,
    observed_vcu_state: Optional[VCUState],
    observed_fault_flags: int,
    observed_active_dtcs: List[str],
    observed_historical_dtcs: List[str],
    fault_detected_during_run: bool,
    recovered_to_normal: bool,
) -> tuple[bool, str]:
    """
    Pure deterministic verdict evaluator.
    A PASS verdict strictly requires observed ECU evidence matching `spec`.
    """
    if observed_vcu_state is None:
        return False, "No VCU status frame observed from receiving controller."

    if spec.key == "NORMAL":
        if observed_vcu_state != VCUState.NORMAL:
            return False, f"Expected NORMAL state, observed {observed_vcu_state.name}."
        if observed_fault_flags != 0 or observed_active_dtcs:
            return False, f"Unexpected fault flags 0x{observed_fault_flags:02X} or active DTCs {observed_active_dtcs}."
        return True, "VCU remained in NORMAL state with zero active faults."

    if spec.verify_recovery:
        if not fault_detected_during_run:
            return False, "Initial timeout fault was not observed prior to recovery."
        if spec.expected_dtc and spec.expected_dtc not in observed_historical_dtcs:
            return False, f"Expected historical DTC {spec.expected_dtc} not recorded."
        if not recovered_to_normal or observed_vcu_state != VCUState.NORMAL:
            return False, f"VCU failed to recover to NORMAL (observed {observed_vcu_state.name})."
        if observed_fault_flags != 0 or observed_active_dtcs:
            return False, f"Fault flags (0x{observed_fault_flags:02X}) or DTCs ({observed_active_dtcs}) remained active after recovery."
        return True, "Initial timeout safe-state verified and VCU recovered cleanly to NORMAL."

    # Fault scenarios 2..8
    reasons: List[str] = []
    if observed_vcu_state != spec.expected_vcu_state:
        reasons.append(f"state={observed_vcu_state.name} (expected {spec.expected_vcu_state.name})")

    if spec.expected_fault_flag != FaultFlag.NONE:
        if not (observed_fault_flags & int(spec.expected_fault_flag)):
            reasons.append(
                f"flag 0x{int(spec.expected_fault_flag):02X} missing in 0x{observed_fault_flags:02X}"
            )

    if spec.expected_dtc is not None and spec.expected_dtc not in observed_active_dtcs:
        reasons.append(f"expected DTC {spec.expected_dtc} not in active {observed_active_dtcs}")

    if reasons:
        return False, "FAIL — " + "; ".join(reasons)

    return True, (
        f"Verified {observed_vcu_state.name}, flags 0x{observed_fault_flags:02X}, "
        f"active DTCs {observed_active_dtcs or ['NONE']}."
    )


class ECUValidationEngine:
    """
    Executes repeatable ECU communication fault verification scenarios against
    any connected TransportBase (MockTransport or future SerialTransport) and
    produces auditable FaultTraceRecord evidence.
    """

    def __init__(self, event_manager: EventManager) -> None:
        self.em = event_manager

    def run_scenario(
        self,
        scenario_key: str,
        sim_start_clock_s: Optional[float] = None,
    ) -> FaultTraceRecord:
        """Execute a single scenario end-to-end and return a FaultTraceRecord."""
        key = scenario_key.upper().strip()
        if key not in SCENARIO_SPECS:
            raise ValueError(f"Unsupported validation scenario: {scenario_key}")

        spec = SCENARIO_SPECS[key]
        is_sim = self.em.transport.mode == MODE_SIMULATION
        clock_s = (
            sim_start_clock_s
            if sim_start_clock_s is not None
            else time.perf_counter()
        )
        trace = FaultTraceRecord(
            trace_id=f"TRC-{uuid.uuid4().hex[:8].upper()}",
            scenario_name=spec.key,
            data_source=self.em.transport.mode,
            timing_clock_source=(
                "SIMULATED_MONOTONIC_STEP_CLOCK"
                if is_sim
                else "PYTHON_MONOTONIC_HOST_CLOCK"
            ),
            expected_vcu_state=spec.expected_vcu_state.name,
            expected_dtc=spec.expected_dtc,
            expected_fault_flag=int(spec.expected_fault_flag),
        )

        if not self.em.transport.is_connected():
            trace.passed = False
            trace.verdict_reason = "Transport is disconnected; cannot execute validation."
            trace.add_event("ERROR", trace.verdict_reason, clock_s)
            return trace

        # 1. Establish clean nominal baseline before injecting fault
        self.em.transport.send_command("RESET", None)
        self.em.dtc_manager.clear_history()
        self.em.set_fault_mode("NORMAL")
        for _ in range(3):
            self.em.tick(now=clock_s)
            clock_s += spec.step_dt_s
        if self.em.latest_vcu and self.em.latest_vcu.last_valid_rx_timestamp is not None:
            trace.last_valid_rx_monotonic_s = self.em.latest_vcu.last_valid_rx_timestamp
        trace.add_event("BASELINE", "Nominal BMS->VCU loop established.", clock_s)

        # 2. Inject scenario fault (for RECOVERY, inject TIMEOUT first)
        inject_mode = "TIMEOUT" if spec.verify_recovery else spec.key
        trace.injection_monotonic_s = clock_s
        cmd_ok = self.em.set_fault_mode(inject_mode)
        if not cmd_ok:
            trace.passed = False
            trace.verdict_reason = f"Transport rejected SET_MODE={inject_mode}."
            trace.add_event("ERROR", trace.verdict_reason, clock_s)
            return trace
        trace.add_event("INJECTION", f"Commanded SET_MODE={inject_mode}.", clock_s)

        # 3. Observe CAN frames & VCU response
        fault_detected = False
        for _ in range(spec.max_steps):
            batch = self.em.tick(now=clock_s)
            for f in batch.frames:
                trace.associated_can_frames.append(
                    {
                        "id_hex": f.id_hex,
                        "dir": f.direction,
                        "dlc": f.dlc,
                        "payload_hex": f.payload_hex,
                        "status": f.status,
                        "ts": round(f.timestamp, 4),
                    }
                )

            vcu = self.em.latest_vcu
            active_codes = [d.code for d in self.em.dtc_manager.get_active_dtcs()]

            if spec.key != "NORMAL" and vcu is not None:
                target_dtc = "C00101" if spec.verify_recovery else spec.expected_dtc
                target_flag = FaultFlag.BMS_TIMEOUT if spec.verify_recovery else spec.expected_fault_flag
                dtc_hit = target_dtc is None or target_dtc in active_codes
                flag_hit = target_flag == FaultFlag.NONE or bool(vcu.active_fault_flags & int(target_flag))
                if dtc_hit and flag_hit:
                    fault_detected = True
                    trace.detection_monotonic_s = clock_s
                    trace.detection_latency_ms = round(
                        (clock_s - trace.injection_monotonic_s) * 1000.0, 2
                    )
                    trace.add_event(
                        "DETECTION",
                        f"VCU entered {vcu.state.name} | Flags 0x{vcu.active_fault_flags:02X} | DTCs {active_codes}",
                        clock_s,
                    )
                    break

            clock_s += spec.step_dt_s

        # 4. Optional recovery phase (Scenario 9)
        recovered = False
        if spec.verify_recovery and fault_detected:
            recovery_start_s = clock_s
            self.em.set_fault_mode("NORMAL")
            trace.add_event("RECOVERY_START", "Restored SET_MODE=NORMAL.", recovery_start_s)
            for _ in range(6):
                clock_s += spec.step_dt_s
                self.em.tick(now=clock_s)
                vcu = self.em.latest_vcu
                active_codes = [d.code for d in self.em.dtc_manager.get_active_dtcs()]
                if vcu and vcu.state == VCUState.NORMAL and vcu.active_fault_flags == 0 and not active_codes:
                    recovered = True
                    trace.recovery_monotonic_s = clock_s
                    trace.recovery_time_ms = round((clock_s - recovery_start_s) * 1000.0, 2)
                    trace.add_event(
                        "RECOVERY_COMPLETE",
                        f"VCU recovered to NORMAL in {trace.recovery_time_ms:.1f} ms.",
                        clock_s,
                    )
                    break

        # 5. Evaluate verdict strictly from observed ECU evidence
        final_vcu = self.em.latest_vcu
        active_dtcs = [d.code for d in self.em.dtc_manager.get_active_dtcs()]
        historical_dtcs = [d.code for d in self.em.dtc_manager.get_all_dtcs()]

        trace.observed_vcu_state = final_vcu.state.name if final_vcu else "NONE"
        trace.observed_fault_flags = final_vcu.active_fault_flags if final_vcu else 0
        trace.observed_dtcs = historical_dtcs if spec.verify_recovery else active_dtcs

        passed, reason = evaluate_evidence(
            spec=spec,
            observed_vcu_state=final_vcu.state if final_vcu else None,
            observed_fault_flags=trace.observed_fault_flags,
            observed_active_dtcs=active_dtcs,
            observed_historical_dtcs=historical_dtcs,
            fault_detected_during_run=fault_detected,
            recovered_to_normal=recovered,
        )
        trace.passed = passed
        trace.verdict_reason = reason
        trace.add_event("VERDICT", f"{'PASS' if passed else 'FAIL'}: {reason}", clock_s)

        # Return transport to NORMAL after test completion
        self.em.set_fault_mode("NORMAL")
        return trace