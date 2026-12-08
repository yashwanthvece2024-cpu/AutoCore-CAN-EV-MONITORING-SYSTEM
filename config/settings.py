"""Global configuration and engineering constants for AutoCore-CAN EV."""

from pathlib import Path
import logging

PROJECT_NAME = "AutoCore-CAN EV"
PROJECT_TITLE = (
    "Low-Cost EV ECU-in-the-Loop Validation, CAN Fault Detection "
    "and Diagnostic Response Platform"
)
APP_VERSION = "0.1.0-phase0"

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "autocore_can.db"
REPORTS_DIR = BASE_DIR / "reports"
ML_MODELS_DIR = BASE_DIR / "ml" / "models"

# Communication mode identifiers
MODE_SIMULATION = "SIMULATION"
MODE_HARDWARE = "HARDWARE"
SIMULATION_BANNER = "SIMULATION MODE — SYNTHETIC DATA"

# Serial bridge defaults [VERIFY baud rate with final ESP32 firmware]
DEFAULT_SERIAL_BAUDRATE = 115200
SERIAL_PROTOCOL_VERSION = "1.0"
SERIAL_TIMEOUT_SEC = 0.1

# Configured test thresholds (aligned with VCU validation logic)
NOMINAL_BMS_PERIOD_MS = 100.0
BMS_TIMEOUT_MS = 500.0
ABNORMAL_FREQ_MIN_PERIOD_MS = 35.0  # > ~28.5 Hz treated as flooding-like
VOLTAGE_MIN_V = 250.0
VOLTAGE_MAX_V = 420.0
SOC_MIN_PCT = 0
SOC_MAX_PCT = 100
DEFAULT_SAFE_TORQUE_PCT = 0


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure root logger for structured debugging."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return logging.getLogger("autocore_can")