"""Data access repository for AutoCore-CAN EV SQLite persistence."""

import json
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Sequence, Union

from config.settings import DB_PATH, MODE_SIMULATION
from core.models import CANFrame, DTCRecord
from database.db import get_connection, init_db


class AutoCoreRepository:
    """Handles all read/write operations for CAN events, DTCs, tests, and ML logs."""

    def __init__(self, db_path: Union[str, Path] = DB_PATH) -> None:
        self.db_path = Path(db_path)
        init_db(self.db_path)

    # --- Test Run Metadata ---

    def start_test_run(
        self,
        data_source: str = MODE_SIMULATION,
        notes: str = "",
        started_at: Optional[float] = None,
    ) -> int:
        ts = started_at if started_at is not None else time.time()
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                "INSERT INTO test_runs (started_at, data_source, notes) VALUES (?, ?, ?)",
                (ts, data_source, notes),
            )
            return int(cur.lastrowid)

    def end_test_run(self, run_id: int, ended_at: Optional[float] = None) -> None:
        ts = ended_at if ended_at is not None else time.time()
        with get_connection(self.db_path) as conn:
            conn.execute(
                "UPDATE test_runs SET ended_at = ? WHERE id = ?",
                (ts, run_id),
            )

    def get_test_runs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM test_runs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- CAN Events ---

    def log_can_frames(
        self,
        frames: Sequence[CANFrame],
        run_id: Optional[int] = None,
    ) -> int:
        if not frames:
            return 0
        payload = [
            (
                run_id,
                f.timestamp,
                f.arbitration_id,
                f.id_hex,
                f.direction,
                f.dlc,
                f.payload_hex,
                f.status,
                f.data_source,
            )
            for f in frames
        ]
        with get_connection(self.db_path) as conn:
            conn.executemany(
                """
                INSERT INTO can_events (
                    run_id, timestamp, arbitration_id, id_hex,
                    direction, dlc, payload_hex, status, data_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                payload,
            )
        return len(payload)

    def get_recent_can_events(
        self,
        limit: int = 200,
        run_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        with get_connection(self.db_path) as conn:
            if run_id is not None:
                rows = conn.execute(
                    "SELECT * FROM can_events WHERE run_id = ? ORDER BY timestamp DESC LIMIT ?",
                    (run_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM can_events ORDER BY timestamp DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    # --- DTC Records ---

    def upsert_dtc(self, dtc: DTCRecord, run_id: Optional[int] = None) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO dtc_records (
                    run_id, code, name, severity, ecu, active,
                    occurrence_count, first_seen, last_seen,
                    associated_can_id, data_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, code) DO UPDATE SET
                    active = excluded.active,
                    occurrence_count = excluded.occurrence_count,
                    last_seen = excluded.last_seen,
                    associated_can_id = excluded.associated_can_id,
                    data_source = excluded.data_source
                """,
                (
                    run_id,
                    dtc.code,
                    dtc.name,
                    dtc.severity,
                    dtc.ecu,
                    1 if dtc.active else 0,
                    dtc.occurrence_count,
                    dtc.first_seen,
                    dtc.last_seen,
                    dtc.associated_can_id,
                    dtc.data_source,
                ),
            )

    def get_dtcs(
        self,
        run_id: Optional[int] = None,
        active_only: bool = False,
    ) -> List[Dict[str, Any]]:
        query = "SELECT * FROM dtc_records WHERE 1=1"
        params: List[Any] = []
        if run_id is not None:
            query += " AND run_id = ?"
            params.append(run_id)
        if active_only:
            query += " AND active = 1"
        query += " ORDER BY last_seen DESC"
        with get_connection(self.db_path) as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    # --- Test Results ---

    def save_test_result(
        self,
        scenario_name: str,
        passed: bool,
        expected_dtc: Optional[str],
        observed_dtcs: Sequence[str],
        expected_vcu_state: str,
        observed_vcu_state: str,
        detection_latency_ms: Optional[float] = None,
        recovery_time_ms: Optional[float] = None,
        notes: str = "",
        data_source: str = MODE_SIMULATION,
        run_id: Optional[int] = None,
        timestamp: Optional[float] = None,
    ) -> int:
        ts = timestamp if timestamp is not None else time.time()
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO test_results (
                    run_id, timestamp, scenario_name, expected_dtc, observed_dtcs,
                    expected_vcu_state, observed_vcu_state, detection_latency_ms,
                    recovery_time_ms, passed, notes, data_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    ts,
                    scenario_name,
                    expected_dtc,
                    ",".join(observed_dtcs),
                    expected_vcu_state,
                    observed_vcu_state,
                    detection_latency_ms,
                    recovery_time_ms,
                    1 if passed else 0,
                    notes,
                    data_source,
                ),
            )
            return int(cur.lastrowid)

    def get_test_results(self, limit: int = 100) -> List[Dict[str, Any]]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM test_results ORDER BY timestamp DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- ML Predictions ---

    def save_ml_prediction(
        self,
        predicted_class: str,
        confidence: Optional[float],
        model_status: str,
        features: Dict[str, Any],
        data_source: str = MODE_SIMULATION,
        run_id: Optional[int] = None,
        timestamp: Optional[float] = None,
    ) -> int:
        ts = timestamp if timestamp is not None else time.time()
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO ml_predictions (
                    run_id, timestamp, predicted_class, confidence,
                    model_status, features_json, data_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    ts,
                    predicted_class,
                    confidence,
                    model_status,
                    json.dumps(features),
                    data_source,
                ),
            )
            return int(cur.lastrowid)

    def get_ml_predictions(self, limit: int = 100) -> List[Dict[str, Any]]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM ml_predictions ORDER BY timestamp DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]