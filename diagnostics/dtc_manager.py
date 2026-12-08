"""Project-defined Diagnostic Trouble Code (DTC) manager for AutoCore-CAN EV."""

import time
from typing import Dict, List, Optional

from config.can_protocol import DTC_CATALOG
from config.settings import MODE_SIMULATION
from core.models import DTCRecord


class DTCManager:
    """Maintains active and historical project-defined DTC records (Non-OEM)."""

    def __init__(self) -> None:
        self._records: Dict[str, DTCRecord] = {}

    def raise_dtc(
        self,
        code: str,
        timestamp: Optional[float] = None,
        associated_can_id: Optional[int] = None,
        data_source: str = MODE_SIMULATION,
    ) -> Optional[DTCRecord]:
        """Activate a project-defined DTC or update its timestamp if already active."""
        if code not in DTC_CATALOG:
            return None

        now = timestamp if timestamp is not None else time.time()
        meta = DTC_CATALOG[code]

        if code in self._records:
            rec = self._records[code]
            rec.last_seen = now
            rec.associated_can_id = associated_can_id
            rec.data_source = data_source
            if not rec.active:
                rec.active = True
                rec.occurrence_count += 1
            return rec

        rec = DTCRecord(
            code=code,
            name=meta["name"],
            severity=meta["severity"],
            ecu=meta["ecu"],
            active=True,
            occurrence_count=1,
            first_seen=now,
            last_seen=now,
            associated_can_id=associated_can_id,
            data_source=data_source,
        )
        self._records[code] = rec
        return rec

    def resolve_dtc(self, code: str, timestamp: Optional[float] = None) -> None:
        """Mark an active DTC as resolved while preserving it in fault history."""
        if code in self._records and self._records[code].active:
            self._records[code].active = False
            if timestamp is not None:
                self._records[code].last_seen = timestamp

    def resolve_all(self, timestamp: Optional[float] = None) -> None:
        """Mark all currently active DTCs as resolved."""
        for code in list(self._records.keys()):
            self.resolve_dtc(code, timestamp=timestamp)

    def get_active_dtcs(self) -> List[DTCRecord]:
        """Return currently active DTC records."""
        return [r for r in self._records.values() if r.active]

    def get_all_dtcs(self) -> List[DTCRecord]:
        """Return all active and historical DTC records."""
        return list(self._records.values())

    def clear_history(self) -> None:
        """Clear all DTC records (used when resetting a test session)."""
        self._records.clear()