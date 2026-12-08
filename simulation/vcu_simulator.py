"""Deterministic STM32F103 VCU simulator for AutoCore-CAN EV Simulation Mode."""

import time
from typing import List, Optional, Tuple

from config.can_protocol import (
    CAN_ID_BMS_STATUS,
    CAN_MAX_DLC,
    FaultFlag,
    KNOWN_CAN_IDS,
    VCUState,
)
from config.settings import (
    ABNORMAL_FREQ_MIN_PERIOD_MS,
    BMS_TIMEOUT_MS,
    DEFAULT_SAFE_TORQUE_PCT,
    MODE_SIMULATION,
    SOC_MAX_PCT,
    SOC_MIN_PCT,
    VOLTAGE_MAX_V,
    VOLTAGE_MIN_V,
)
from communication.can_decoder import (
    CANProtocolError,
    decode_bms_frame,
    encode_vcu_frame,
)
from core.models import CANFrame, DTCRecord, VCUStatus
from diagnostics.dtc_manager import DTCManager

RECOVERY_VALID_FRAMES_REQUIRED = 3
NOMINAL_TORQUE_PCT = 65
WARNING_TORQUE_PCT = 30


class VCUSimulator:
    """
    Simulates STM32F103 VCU deterministic CAN validation, fault flags,
    DTC generation, simulated safe-state entry, and recovery.
    """

    def __init__(self, dtc_manager: Optional[DTCManager] = None) -> None:
        self.dtc_manager = dtc_manager if dtc_manager is not None else DTCManager()
        self.reset()

    def reset(self) -> None:
        """Reset VCU state to INIT with no accepted BMS values."""
        self._state: VCUState = VCUState.INIT
        self._active_flags: int = int(FaultFlag.NONE)
        self._last_accepted_voltage_v: float = 0.0
        self._last_accepted_current_a: Optional[float] = None
        self._last_accepted_soc_pct: Optional[int] = None
        self._last_accepted_bms_counter: int = 0
        self._last_rx_bms_counter: Optional[int] = None
        self._has_accepted_bms: bool = False

        self._vcu_rolling_counter: int = 0
        self._last_bms_rx_time: Optional[float] = None
        self._last_valid_rx_time: Optional[float] = None
        self._last_bms_payload: Optional[bytes] = None
        self._consecutive_valid_frames: int = 0

        self.accepted_frame_count: int = 0
        self.rejected_frame_count: int = 0
        self.dtc_manager.clear_history()

    def process_frames(
        self,
        incoming_frames: List[CANFrame],
        now: Optional[float] = None,
    ) -> Tuple[VCUStatus, CANFrame, List[DTCRecord]]:
        """
        Validate incoming CAN frames, update VCU state/DTCs, and emit CAN ID 0x181.
        Never copies invalid BMS signals into last_accepted_* fields.
        """
        current_time = now if now is not None else time.time()
        triggered_dtcs: List[DTCRecord] = []
        step_had_fault = False
        bms_frames_seen = 0

        for frame in incoming_frames:
            frame_time = frame.timestamp or current_time

            # 1. Unknown CAN ID check -> C00104
            if frame.arbitration_id not in KNOWN_CAN_IDS:
                self.rejected_frame_count += 1
                self._active_flags |= int(FaultFlag.UNKNOWN_CAN_ID)
                self._consecutive_valid_frames = 0
                step_had_fault = True
                rec = self.dtc_manager.raise_dtc(
                    "C00104",
                    timestamp=frame_time,
                    associated_can_id=frame.arbitration_id,
                    data_source=MODE_SIMULATION,
                )
                if rec:
                    triggered_dtcs.append(rec)
                continue

            if frame.arbitration_id != CAN_ID_BMS_STATUS:
                continue

            bms_frames_seen += 1

            # 2. DLC check
            if frame.dlc != CAN_MAX_DLC:
                self.rejected_frame_count += 1
                self._consecutive_valid_frames = 0
                step_had_fault = True
                continue

            # 3. Abnormal message frequency / flooding check -> C00105
            if self._last_bms_rx_time is not None:
                dt_ms = (frame_time - self._last_bms_rx_time) * 1000.0
                if 0.0 <= dt_ms < ABNORMAL_FREQ_MIN_PERIOD_MS:
                    self.rejected_frame_count += 1
                    self._active_flags |= int(FaultFlag.ABNORMAL_FREQ)
                    self._consecutive_valid_frames = 0
                    step_had_fault = True
                    rec = self.dtc_manager.raise_dtc(
                        "C00105",
                        timestamp=frame_time,
                        associated_can_id=frame.arbitration_id,
                        data_source=MODE_SIMULATION,
                    )
                    if rec:
                        triggered_dtcs.append(rec)
                    self._last_bms_rx_time = frame_time
                    continue

            self._last_bms_rx_time = frame_time

            # 4. Decode 0x180 payload
            try:
                bms = decode_bms_frame(frame)
            except CANProtocolError:
                self.rejected_frame_count += 1
                self._consecutive_valid_frames = 0
                step_had_fault = True
                continue

            frame_valid = True

            # 5. Stale / repeated identical payload check -> C00106
            if self._last_bms_payload is not None and frame.data == self._last_bms_payload:
                self._active_flags |= int(FaultFlag.STALE_SEQUENCE)
                frame_valid = False
                rec = self.dtc_manager.raise_dtc(
                    "C00106",
                    timestamp=frame_time,
                    associated_can_id=frame.arbitration_id,
                    data_source=MODE_SIMULATION,
                )
                if rec:
                    triggered_dtcs.append(rec)
            # 6. Rolling-counter check -> C00103 (tracks sequence progression)
            elif self._last_rx_bms_counter is not None:
                expected_counter = (self._last_rx_bms_counter + 1) % 256
                if bms.rolling_counter != expected_counter:
                    self._active_flags |= int(FaultFlag.ROLLING_COUNTER)
                    frame_valid = False
                    rec = self.dtc_manager.raise_dtc(
                        "C00103",
                        timestamp=frame_time,
                        associated_can_id=frame.arbitration_id,
                        data_source=MODE_SIMULATION,
                    )
                    if rec:
                        triggered_dtcs.append(rec)

            self._last_rx_bms_counter = bms.rolling_counter

            # 7. Voltage range validation -> C00102
            if not (VOLTAGE_MIN_V <= bms.voltage_v <= VOLTAGE_MAX_V):
                self._active_flags |= int(FaultFlag.INVALID_VOLTAGE)
                frame_valid = False
                rec = self.dtc_manager.raise_dtc(
                    "C00102",
                    timestamp=frame_time,
                    associated_can_id=frame.arbitration_id,
                    data_source=MODE_SIMULATION,
                )
                if rec:
                    triggered_dtcs.append(rec)

            # 8. SOC range validation -> FaultFlag.INVALID_SOC [VERIFY DTC mapping]
            if not (SOC_MIN_PCT <= bms.soc_pct <= SOC_MAX_PCT):
                self._active_flags |= int(FaultFlag.INVALID_SOC)
                frame_valid = False

            self._last_bms_payload = frame.data

            if frame_valid:
                self.accepted_frame_count += 1
                self._last_accepted_voltage_v = bms.voltage_v
                self._last_accepted_current_a = bms.current_a
                self._last_accepted_soc_pct = bms.soc_pct
                self._last_accepted_bms_counter = bms.rolling_counter
                self._has_accepted_bms = True
                self._last_valid_rx_time = frame_time
                self._consecutive_valid_frames += 1
            else:
                self.rejected_frame_count += 1
                self._consecutive_valid_frames = 0
                step_had_fault = True

        # 9. BMS communication timeout check -> C00101
        if bms_frames_seen == 0 and self._last_valid_rx_time is not None:
            elapsed_ms = (current_time - self._last_valid_rx_time) * 1000.0
            if elapsed_ms >= BMS_TIMEOUT_MS:
                self._active_flags |= int(FaultFlag.BMS_TIMEOUT)
                self._consecutive_valid_frames = 0
                step_had_fault = True
                rec = self.dtc_manager.raise_dtc(
                    "C00101",
                    timestamp=current_time,
                    associated_can_id=CAN_ID_BMS_STATUS,
                    data_source=MODE_SIMULATION,
                )
                if rec:
                    triggered_dtcs.append(rec)

        # 10. Recovery check after consecutive clean frames
        if not step_had_fault and self._consecutive_valid_frames >= RECOVERY_VALID_FRAMES_REQUIRED:
            self._active_flags = int(FaultFlag.NONE)
            self.dtc_manager.resolve_all(timestamp=current_time)

        # 11. Deterministic VCU state machine and simulated torque output
        critical_mask = (
            int(FaultFlag.BMS_TIMEOUT)
            | int(FaultFlag.INVALID_VOLTAGE)
            | int(FaultFlag.ABNORMAL_FREQ)
        )
        if self._active_flags & critical_mask:
            self._state = VCUState.SIMULATED_SAFE_STATE
            torque_pct = DEFAULT_SAFE_TORQUE_PCT
        elif self._active_flags != int(FaultFlag.NONE):
            self._state = VCUState.WARNING
            torque_pct = WARNING_TORQUE_PCT
        elif self._has_accepted_bms:
            self._state = VCUState.NORMAL
            torque_pct = NOMINAL_TORQUE_PCT
        else:
            self._state = VCUState.INIT
            torque_pct = DEFAULT_SAFE_TORQUE_PCT

        vcu_counter = self._vcu_rolling_counter
        self._vcu_rolling_counter = (self._vcu_rolling_counter + 1) % 256

        vcu_frame = encode_vcu_frame(
            state=self._state,
            active_fault_flags=self._active_flags,
            last_accepted_voltage_v=self._last_accepted_voltage_v,
            simulated_torque_pct=torque_pct,
            last_accepted_bms_counter=self._last_accepted_bms_counter,
            vcu_rolling_counter=vcu_counter,
            data_source=MODE_SIMULATION,
        )
        vcu_frame.timestamp = current_time

        status = VCUStatus(
            state=self._state,
            active_fault_flags=self._active_flags,
            last_accepted_voltage_v=self._last_accepted_voltage_v,
            simulated_torque_pct=torque_pct,
            last_accepted_bms_counter=self._last_accepted_bms_counter,
            vcu_rolling_counter=vcu_counter,
            last_accepted_current_a=self._last_accepted_current_a,
            last_accepted_soc_pct=self._last_accepted_soc_pct,
            last_valid_rx_timestamp=self._last_valid_rx_time,
            timestamp=current_time,
            data_source=MODE_SIMULATION,
        )
        return status, vcu_frame, triggered_dtcs