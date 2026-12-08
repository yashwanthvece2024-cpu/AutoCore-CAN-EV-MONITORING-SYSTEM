"""Software Simulation Transport implementing TransportBase for Mode A."""

import time
from typing import Any, Optional

from communication.transport_base import TransportBase, TransportBatch
from config.settings import MODE_SIMULATION
from diagnostics.dtc_manager import DTCManager
from simulation.bms_simulator import BMSSimulator
from simulation.fault_generator import FaultGenerator
from simulation.vcu_simulator import VCUSimulator


class MockTransport(TransportBase):
    """
    Mode A (Software Simulation) transport.
    Runs the ESP32 BMS simulator, fault injector, and STM32 VCU simulator locally
    without requiring physical hardware.
    """

    def __init__(self, seed: int = 42) -> None:
        self._connected: bool = False
        self.dtc_manager = DTCManager()
        self.bms_sim = BMSSimulator(seed=seed)
        self.fault_gen = FaultGenerator()
        self.vcu_sim = VCUSimulator(dtc_manager=self.dtc_manager)

    @property
    def mode(self) -> str:
        return MODE_SIMULATION

    @property
    def active_fault_mode(self) -> str:
        return self.fault_gen.mode

    def connect(self) -> bool:
        self._connected = True
        return True

    def disconnect(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def send_command(self, name: str, value: Any = None) -> bool:
        """Process control commands matching the future ESP32 serial contract."""
        if not self._connected:
            return False

        cmd = str(name).upper().strip()
        if cmd == "SET_MODE":
            return self.fault_gen.set_mode(str(value))
        if cmd == "RESET":
            self.bms_sim.reset()
            self.vcu_sim.reset()
            self.fault_gen.set_mode("NORMAL")
            return True
        if cmd == "CLEAR_DTCS":
            self.dtc_manager.clear_history()
            return True
        return False

    def poll_events(self, now: Optional[float] = None) -> TransportBatch:
        """Advance the simulated BMS -> CAN Bus -> VCU cycle by one step."""
        if not self._connected:
            return TransportBatch(errors=["MockTransport is not connected."])

        timestamp = now if now is not None else time.time()

        nominal_tel, nominal_frame = self.bms_sim.step(timestamp=timestamp)
        tx_tel, bus_frames = self.fault_gen.apply(
            nominal_tel, nominal_frame, timestamp=timestamp
        )

        vcu_status, vcu_frame, triggered_dtcs = self.vcu_sim.process_frames(
            bus_frames, now=timestamp
        )

        all_frames = list(bus_frames) + [vcu_frame]
        return TransportBatch(
            frames=all_frames,
            bms_telemetry=tx_tel,
            vcu_status=vcu_status,
            dtc_events=triggered_dtcs,
            errors=[],
        )