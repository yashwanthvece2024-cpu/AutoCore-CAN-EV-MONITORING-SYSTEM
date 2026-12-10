"""SQLite connection management and schema initialization for AutoCore-CAN EV."""

from pathlib import Path
import sqlite3
from typing import Union

from config.settings import DB_PATH

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS test_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL NOT NULL,
    ended_at REAL,
    data_source TEXT NOT NULL,
    notes TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS can_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    timestamp REAL NOT NULL,
    arbitration_id INTEGER NOT NULL,
    id_hex TEXT NOT NULL,
    direction TEXT NOT NULL,
    dlc INTEGER NOT NULL,
    payload_hex TEXT NOT NULL,
    status TEXT NOT NULL,
    data_source TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES test_runs(id)
);

CREATE INDEX IF NOT EXISTS idx_can_events_run_ts
    ON can_events (run_id, timestamp DESC);

CREATE TABLE IF NOT EXISTS dtc_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    severity TEXT NOT NULL,
    ecu TEXT NOT NULL,
    active INTEGER NOT NULL,
    occurrence_count INTEGER NOT NULL,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    associated_can_id INTEGER,
    data_source TEXT NOT NULL,
    UNIQUE(run_id, code),
    FOREIGN KEY (run_id) REFERENCES test_runs(id)
);

CREATE TABLE IF NOT EXISTS test_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    timestamp REAL NOT NULL,
    scenario_name TEXT NOT NULL,
    expected_dtc TEXT,
    observed_dtcs TEXT,
    expected_vcu_state TEXT,
    observed_vcu_state TEXT,
    detection_latency_ms REAL,
    recovery_time_ms REAL,
    passed INTEGER NOT NULL,
    notes TEXT DEFAULT '',
    data_source TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES test_runs(id)
);

CREATE TABLE IF NOT EXISTS ml_predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    timestamp REAL NOT NULL,
    predicted_class TEXT NOT NULL,
    confidence REAL,
    model_status TEXT NOT NULL,
    features_json TEXT NOT NULL,
    data_source TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES test_runs(id)
);
"""


def get_connection(db_path: Union[str, Path] = DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection with row access by column name and WAL enabled."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db(db_path: Union[str, Path] = DB_PATH) -> Path:
    """Initialize all AutoCore-CAN EV tables if they do not exist."""
    path = Path(db_path)
    with get_connection(path) as conn:
        conn.executescript(SCHEMA_SQL)
    return path