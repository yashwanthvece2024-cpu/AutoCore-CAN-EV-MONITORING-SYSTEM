"""Central state and bounded ring-buffer event manager for AutoCore-CAN EV."""

from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

from communication.transport_base import TransportBase, TransportBatch
from config.can_protocol import VCUState
from core.models import BMSTelemetry, CANFrame, DTCRecord, VCUStatus
from diagnostics.dtc_manager import DTCManager


class EventManager:
    """
    Aggregates transport events into bounded memory buffers for the UI,
    diagnostics, and ML feature extractor without mixing BMS and VCU state.
    """

    def __init__(
        self,
        transport: TransportBase,
        max_frames: int = 2000,
        max_telemetry: int = 500,
    ) -> None:
        self.transport: TransportBase = transport
        self.dtc_manager: DTCManager = DTCManager()

        self.can_frames: Deque[CANFrame] = deque(maxlen=max_frames)
        self.bms_history: Deque[BMSTelemetry] = deque(maxlen=max_telemetry)
        self.vcu_history: Deque[VCUStatus] = deque(maxlen=max_telemetry)
        self.vcu_transitions: List[Tuple[float, str, str]] = []
        self.errors: Deque[str] = deque(maxlen=100)

        self.latest_bms: Optional[BMSTelemetry] = None
        self.latest_vcu: Optional[VCUStatus] = None
        self.latest_dtc: Optional[DTCRecord] = None
        self.active_fault_mode: str = "NORMAL"
        self.is_paused: bool = False

    def switch_transport(self, new_transport: TransportBase) -> None:
        """Swap between MockTransport and SerialTransport with full state isolation."""
        if self.transport.is_connected():
            self.transport.disconnect()
        self.transport = new_transport
        self.reset_session_state()

    def reset_session_state(self) -> None:
        """Clear buffers, live telemetry snapshots, and DTCs so modes never mix."""
        self.clear_logs()
        self.latest_bms = None
        self.latest_vcu = None
        self.latest_dtc = None
        self.active_fault_mode = "NORMAL"
        self.dtc_manager.clear_history()

    def clear_logs(self) -> None:
        """Clear frame/telemetry buffers while keeping the active connection."""
        self.can_frames.clear()
        self.bms_history.clear()
        self.vcu_history.clear()
        self.vcu_transitions.clear()
        self.errors.clear()

    def set_fault_mode(self, mode: str) -> bool:
        """Send SET_MODE command through the active transport."""
        ok = self.transport.send_command("SET_MODE", mode)
        if ok:
            self.active_fault_mode = str(mode).upper().strip()
        return ok

    def tick(self, now: Optional[float] = None) -> TransportBatch:
        """Poll the active transport and update all live buffers and DTC state."""
        try:
            batch = self.transport.poll_events(now=now)  # type: ignore[call-arg]
        except TypeError:
            batch = self.transport.poll_events()

        for err in batch.errors:
            self.errors.append(err)

        if not self.is_paused:
            for frame in batch.frames:
                self.can_frames.append(frame)

        if batch.bms_telemetry is not None:
            self.latest_bms = batch.bms_telemetry
            self.bms_history.append(batch.bms_telemetry)

        if batch.vcu_status is not None:
            prev_state = self.latest_vcu.state if self.latest_vcu is not None else None
            if prev_state is not None and prev_state != batch.vcu_status.state:
                self.vcu_transitions.append(
                    (
                        batch.vcu_status.timestamp,
                        prev_state.name,
                        batch.vcu_status.state.name,
                    )
                )
            self.latest_vcu = batch.vcu_status
            self.vcu_history.append(batch.vcu_status)

            if batch.vcu_status.active_fault_flags == 0:
                self.dtc_manager.resolve_all(timestamp=batch.vcu_status.timestamp)

        for dtc in batch.dtc_events:
            rec = self.dtc_manager.raise_dtc(
                code=dtc.code,
                timestamp=dtc.last_seen,
                associated_can_id=dtc.associated_can_id,
                data_source=dtc.data_source,
            )
            if rec is not None:
                self.latest_dtc = rec

        return batch

    def get_summary(self) -> Dict[str, object]:
        """Return a snapshot dict for the System Overview page."""
        return {
            "mode": self.transport.mode,
            "connected": self.transport.is_connected(),
            "active_fault_mode": self.active_fault_mode,
            "active_dtc_count": len(self.dtc_manager.get_active_dtcs()),
            "total_dtc_count": len(self.dtc_manager.get_all_dtcs()),
            "buffered_frames": len(self.can_frames),
            "vcu_state": self.latest_vcu.state.name if self.latest_vcu else VCUState.INIT.name,
        }