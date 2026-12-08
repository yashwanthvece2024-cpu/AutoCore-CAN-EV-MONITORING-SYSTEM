"""Deterministic CAN fault injector covering all 8 locked AutoCore-CAN EV scenarios."""

from typing import List, Optional, Tuple
import time

from config.can_protocol import BMSStatus, FAULT_MODES
from config.settings import MODE_SIMULATION
from communication.can_decoder import encode_bms_frame
from core.models import BMSTelemetry, CANFrame

UNKNOWN_TEST_CAN_ID = 0x299  # Unauthorized standard 11-bit ID for fault scenario 6


class FaultGenerator:
    """Applies a selected fault injection mode to outgoing simulated BMS frames."""

    def __init__(self) -> None:
        self._mode: str = "NORMAL"
        self._frozen_counter: Optional[int] = None
        self._stale_frame: Optional[CANFrame] = None
        self._stale_telemetry: Optional[BMSTelemetry] = None

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> bool:
        """Switch active fault mode; returns False if mode is unsupported."""
        normalized = str(mode).upper().strip()
        if normalized not in FAULT_MODES:
            return False
        self._mode = normalized
        if normalized != "REPEAT_COUNTER":
            self._frozen_counter = None
        if normalized != "STALE_SEQUENCE":
            self._stale_frame = None
            self._stale_telemetry = None
        return True

    def apply(
        self,
        telemetry: BMSTelemetry,
        nominal_frame: CANFrame,
        timestamp: float | None = None,
    ) -> Tuple[Optional[BMSTelemetry], List[CANFrame]]:
        """Transform nominal BMS output according to the active fault scenario."""
        now = timestamp if timestamp is not None else nominal_frame.timestamp

        # 1. NORMAL
        if self._mode == "NORMAL":
            return telemetry, [nominal_frame]

        # 2. TIMEOUT — suppress BMS frames completely
        if self._mode == "TIMEOUT":
            return None, []

        # 3. INVALID_VOLTAGE — exceed configured 420.0 V upper bound
        if self._mode == "INVALID_VOLTAGE":
            bad_v = 465.0
            bad_tel = BMSTelemetry(
                voltage_v=bad_v,
                current_a=telemetry.current_a,
                soc_pct=telemetry.soc_pct,
                status=BMSStatus.CRITICAL,
                rolling_counter=telemetry.rolling_counter,
                timestamp=now,
                data_source=MODE_SIMULATION,
            )
            bad_frame = encode_bms_frame(
                voltage_v=bad_v,
                current_a=telemetry.current_a,
                soc_pct=telemetry.soc_pct,
                status=BMSStatus.CRITICAL,
                rolling_counter=telemetry.rolling_counter,
                data_source=MODE_SIMULATION,
            )
            bad_frame.timestamp = now
            return bad_tel, [bad_frame]

        # 4. INVALID_SOC — exceed 0–100% range
        if self._mode == "INVALID_SOC":
            bad_soc = 125
            bad_tel = BMSTelemetry(
                voltage_v=telemetry.voltage_v,
                current_a=telemetry.current_a,
                soc_pct=bad_soc,
                status=BMSStatus.WARNING,
                rolling_counter=telemetry.rolling_counter,
                timestamp=now,
                data_source=MODE_SIMULATION,
            )
            bad_frame = encode_bms_frame(
                voltage_v=telemetry.voltage_v,
                current_a=telemetry.current_a,
                soc_pct=bad_soc,
                status=BMSStatus.WARNING,
                rolling_counter=telemetry.rolling_counter,
                data_source=MODE_SIMULATION,
            )
            bad_frame.timestamp = now
            return bad_tel, [bad_frame]

        # 5. REPEAT_COUNTER — freeze rolling counter while telemetry updates
        if self._mode == "REPEAT_COUNTER":
            if self._frozen_counter is None:
                self._frozen_counter = telemetry.rolling_counter
            bad_tel = BMSTelemetry(
                voltage_v=telemetry.voltage_v,
                current_a=telemetry.current_a,
                soc_pct=telemetry.soc_pct,
                status=telemetry.status,
                rolling_counter=self._frozen_counter,
                timestamp=now,
                data_source=MODE_SIMULATION,
            )
            bad_frame = encode_bms_frame(
                voltage_v=telemetry.voltage_v,
                current_a=telemetry.current_a,
                soc_pct=telemetry.soc_pct,
                status=telemetry.status,
                rolling_counter=self._frozen_counter,
                data_source=MODE_SIMULATION,
            )
            bad_frame.timestamp = now
            return bad_tel, [bad_frame]

        # 6. UNKNOWN_ID — inject unauthorized CAN ID alongside nominal BMS traffic
        if self._mode == "UNKNOWN_ID":
            rogue_frame = CANFrame(
                arbitration_id=UNKNOWN_TEST_CAN_ID,
                data=bytes([0xDE, 0xAD, 0xBE, 0xEF, 0x01, 0x02, 0x03, 0x04]),
                timestamp=now,
                direction="TX",
                data_source=MODE_SIMULATION,
                status="FAULT_INJECTED",
            )
            return telemetry, [nominal_frame, rogue_frame]

        # 7. FLOOD — emit high-frequency burst (10 ms spacing -> 100 Hz)
        if self._mode == "FLOOD":
            burst: List[CANFrame] = []
            for i in range(5):
                f = encode_bms_frame(
                    voltage_v=telemetry.voltage_v,
                    current_a=telemetry.current_a,
                    soc_pct=telemetry.soc_pct,
                    status=telemetry.status,
                    rolling_counter=(telemetry.rolling_counter + i) % 256,
                    data_source=MODE_SIMULATION,
                )
                f.timestamp = now + (i * 0.010)
                f.status = "FLOOD_BURST"
                burst.append(f)
            return telemetry, burst

        # 8. STALE_SEQUENCE — replay identical frozen payload bytes repeatedly
        if self._mode == "STALE_SEQUENCE":
            if self._stale_frame is None:
                self._stale_frame = nominal_frame
                self._stale_telemetry = telemetry
            replayed = CANFrame(
                arbitration_id=self._stale_frame.arbitration_id,
                data=self._stale_frame.data,
                timestamp=now,
                direction="TX",
                data_source=MODE_SIMULATION,
                status="STALE_REPLAY",
            )
            assert self._stale_telemetry is not None
            return self._stale_telemetry, [replayed]

        return telemetry, [nominal_frame]