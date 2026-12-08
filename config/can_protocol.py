"""Locked Classical CAN 2.0 protocol specification for AutoCore-CAN EV."""

from enum import IntEnum
from typing import Dict

# Bus parameters (Locked)
CAN_BITRATE_BPS = 500_000
CAN_MAX_DLC = 8
CAN_STANDARD_ID_MAX = 0x7FF

# CAN Identifiers (Locked)
CAN_ID_BMS_STATUS = 0x180       # ESP32 BMS -> STM32 VCU (100 ms)
CAN_ID_VCU_STATUS = 0x181       # STM32 VCU -> ESP32 (~100 ms)
CAN_ID_VCU_DIAG_EVENT = 0x182   # STM32 VCU diagnostic event on status change
CAN_ID_DIAG_REQ = 0x700         # Project-defined diagnostic request
CAN_ID_DIAG_RESP = 0x708        # Project-defined diagnostic response

KNOWN_CAN_IDS = {
    CAN_ID_BMS_STATUS,
    CAN_ID_VCU_STATUS,
    CAN_ID_VCU_DIAG_EVENT,
    CAN_ID_DIAG_REQ,
    CAN_ID_DIAG_RESP,
}

# Signal scaling (Locked)
VOLTAGE_SCALE = 0.1  # 0.1 V per bit (uint16 LE)
CURRENT_SCALE = 0.1  # 0.1 A per bit (int16 LE)


class BMSStatus(IntEnum):
    NORMAL = 0
    WARNING = 1
    CRITICAL = 2


class VCUState(IntEnum):
    INIT = 0
    NORMAL = 1
    WARNING = 2
    SIMULATED_SAFE_STATE = 3


class FaultFlag(IntEnum):
    """Bitmask flags for Byte 1 of CAN ID 0x181 [VERIFY bit positions with STM32]."""
    NONE = 0x00
    BMS_TIMEOUT = 0x01
    INVALID_VOLTAGE = 0x02
    ROLLING_COUNTER = 0x04
    UNKNOWN_CAN_ID = 0x08
    ABNORMAL_FREQ = 0x10
    STALE_SEQUENCE = 0x20
    INVALID_SOC = 0x40


# Project-defined DTC catalog (Non-OEM)
DTC_CATALOG: Dict[str, Dict[str, str]] = {
    "C00101": {
        "name": "BMS communication timeout",
        "severity": "CRITICAL",
        "ecu": "STM32_VCU",
        "origin": "PROJECT_DEFINED",
    },
    "C00102": {
        "name": "Battery voltage outside configured test range",
        "severity": "CRITICAL",
        "ecu": "STM32_VCU",
        "origin": "PROJECT_DEFINED",
    },
    "C00103": {
        "name": "Rolling-counter mismatch",
        "severity": "WARNING",
        "ecu": "STM32_VCU",
        "origin": "PROJECT_DEFINED",
    },
    "C00104": {
        "name": "Unknown CAN identifier",
        "severity": "WARNING",
        "ecu": "STM32_VCU",
        "origin": "PROJECT_DEFINED",
    },
    "C00105": {
        "name": "Abnormal message frequency",
        "severity": "CRITICAL",
        "ecu": "STM32_VCU",
        "origin": "PROJECT_DEFINED",
    },
    "C00106": {
        "name": "Repeated/stale message sequence",
        "severity": "WARNING",
        "ecu": "STM32_VCU",
        "origin": "PROJECT_DEFINED",
    },
}

# Fault injection modes (mapped to ESP32 SET_MODE serial commands in Phase 5)
FAULT_MODES = (
    "NORMAL",
    "TIMEOUT",
    "INVALID_VOLTAGE",
    "INVALID_SOC",
    "REPEAT_COUNTER",
    "UNKNOWN_ID",
    "FLOOD",
    "STALE_SEQUENCE",
)