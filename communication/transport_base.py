"""Abstract transport interface decoupling UI/Core from Simulation vs. Serial Hardware."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, List, Optional

from core.models import BMSTelemetry, CANFrame, DTCRecord, VCUStatus


@dataclass
class TransportBatch:
    """Structured batch of events returned by a single transport poll."""
    frames: List[CANFrame] = field(default_factory=list)
    bms_telemetry: Optional[BMSTelemetry] = None
    vcu_status: Optional[VCUStatus] = None
    dtc_events: List[DTCRecord] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


class TransportBase(ABC):
    """Common interface implemented by MockTransport and SerialTransport."""

    @property
    @abstractmethod
    def mode(self) -> str:
        """Return 'SIMULATION' or 'HARDWARE'."""

    @abstractmethod
    def connect(self) -> bool:
        """Establish connection to the simulation engine or serial bridge."""

    @abstractmethod
    def disconnect(self) -> None:
        """Safely close connection and release resources."""

    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if transport is currently active."""

    @abstractmethod
    def poll_events(self) -> TransportBatch:
        """Fetch latest frames, telemetry, VCU status, and diagnostic events."""

    @abstractmethod
    def send_command(self, name: str, value: Any) -> bool:
        """Send a control or fault-injection command (e.g., SET_MODE)."""