"""Synthetic ESP32 BMS telemetry generator for Simulation Mode."""

import math
import random
import time
from typing import Tuple

from config.can_protocol import BMSStatus
from config.settings import MODE_SIMULATION
from communication.can_decoder import encode_bms_frame
from core.models import BMSTelemetry, CANFrame


class BMSSimulator:
    """Simulates the ESP32 BMS transmitting CAN ID 0x180 every 100 ms."""

    def __init__(
        self,
        base_voltage_v: float = 372.0,
        base_current_a: float = 48.0,
        initial_soc_pct: int = 82,
        seed: int = 42,
    ) -> None:
        self._rng = random.Random(seed)
        self._base_voltage_v = base_voltage_v
        self._base_current_a = base_current_a
        self._soc_float = float(initial_soc_pct)
        self._rolling_counter = 0
        self._tick = 0

    def reset(self) -> None:
        """Reset synthetic battery state and rolling counter."""
        self._rolling_counter = 0
        self._tick = 0

    def step(self, timestamp: float | None = None) -> Tuple[BMSTelemetry, CANFrame]:
        """Generate one nominal BMS telemetry sample and encoded 0x180 CAN frame."""
        now = timestamp if timestamp is not None else time.time()
        self._tick += 1

        # Mild, realistic synthetic ripple within configured nominal EV bounds
        wave = math.sin(self._tick * 0.15)
        voltage_v = round(self._base_voltage_v + (wave * 1.4) + self._rng.uniform(-0.3, 0.3), 1)
        current_a = round(self._base_current_a + (wave * 6.5) + self._rng.uniform(-1.0, 1.0), 1)

        # Very gradual synthetic discharge
        self._soc_float = max(20.0, self._soc_float - 0.005)
        soc_pct = int(round(self._soc_float))

        status = BMSStatus.NORMAL
        counter = self._rolling_counter
        self._rolling_counter = (self._rolling_counter + 1) % 256

        telemetry = BMSTelemetry(
            voltage_v=voltage_v,
            current_a=current_a,
            soc_pct=soc_pct,
            status=status,
            rolling_counter=counter,
            timestamp=now,
            data_source=MODE_SIMULATION,
        )

        frame = encode_bms_frame(
            voltage_v=voltage_v,
            current_a=current_a,
            soc_pct=soc_pct,
            status=status,
            rolling_counter=counter,
            data_source=MODE_SIMULATION,
        )
        frame.timestamp = now
        return telemetry, frame