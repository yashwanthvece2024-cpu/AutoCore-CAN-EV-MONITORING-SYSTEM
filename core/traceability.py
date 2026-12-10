"""Structured Fault-to-Response Traceability records for AutoCore-CAN EV."""

from dataclasses import dataclass, field
import json
import time
from typing import Any, Dict, List, Optional

from config.settings import MODE_SIMULATION


@dataclass
class TraceEvent:
    """Single timestamped lifecycle event inside a fault validation trace."""
    stage: str
    detail: str
    monotonic_s: float
    wall_ts: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class FaultTraceRecord:
    """
    End-to-end diagnostic evidence record linking:
    1. Fault injection -> 2. CAN frame activity -> 3. VCU reception ->
    4. Fault detection -> 5. DTC recording -> 6. Simulated safe-state response ->
    7. Diagnostic retrieval -> 8. Communication recovery.
    """
    trace_id: str
    scenario_name: str
    data_source: str = MODE_SIMULATION
    timing_clock_source: str = "PYTHON_MONOTONIC_SIMULATION"
    injection_monotonic_s: Optional[float] = None
    last_valid_rx_monotonic_s: Optional[float] = None
    detection_monotonic_s: Optional[float] = None
    recovery_monotonic_s: Optional[float] = None

    expected_vcu_state: str = ""
    observed_vcu_state: str = ""
    expected_dtc: Optional[str] = None
    observed_dtcs: List[str] = field(default_factory=list)
    expected_fault_flag: Optional[int] = None
    observed_fault_flags: int = 0

    detection_latency_ms: Optional[float] = None
    recovery_time_ms: Optional[float] = None
    passed: bool = False
    verdict_reason: str = ""

    associated_can_frames: List[Dict[str, Any]] = field(default_factory=list)
    events: List[TraceEvent] = field(default_factory=list)

    def add_event(
        self,
        stage: str,
        detail: str,
        monotonic_s: float,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.events.append(
            TraceEvent(
                stage=stage,
                detail=detail,
                monotonic_s=monotonic_s,
                metadata=metadata or {},
            )
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "scenario_name": self.scenario_name,
            "data_source": self.data_source,
            "timing_clock_source": self.timing_clock_source,
            "expected_vcu_state": self.expected_vcu_state,
            "observed_vcu_state": self.observed_vcu_state,
            "expected_dtc": self.expected_dtc,
            "observed_dtcs": list(self.observed_dtcs),
            "expected_fault_flag": self.expected_fault_flag,
            "observed_fault_flags": self.observed_fault_flags,
            "detection_latency_ms": self.detection_latency_ms,
            "recovery_time_ms": self.recovery_time_ms,
            "passed": self.passed,
            "verdict_reason": self.verdict_reason,
            "frame_count": len(self.associated_can_frames),
            "events": [
                {
                    "stage": e.stage,
                    "detail": e.detail,
                    "monotonic_s": round(e.monotonic_s, 6),
                    "metadata": e.metadata,
                }
                for e in self.events
            ],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)