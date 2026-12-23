"""Minimal Single-Frame ISO-TP (ISO 15765-2) framing for AutoCore-CAN EV."""

from typing import Tuple

MAX_SF_LEN = 7


class ISOTPError(ValueError):
    """Raised when an ISO-TP single frame is malformed or unsupported."""


def encode_single_frame(payload: bytes) -> bytes:
    """Encode 1..7 UDS payload bytes into an 8-byte Classical CAN Single Frame."""
    if not (1 <= len(payload) <= MAX_SF_LEN):
        raise ISOTPError(
            f"Single-frame ISO-TP supports 1..{MAX_SF_LEN} bytes; got {len(payload)}."
        )
    pci = len(payload) & 0x0F  # Frame type 0x0 (Single Frame) | SF_DL
    return bytes([pci]) + payload + bytes(MAX_SF_LEN - len(payload))


def decode_single_frame(can_data: bytes) -> Tuple[int, bytes]:
    """Decode an 8-byte Classical CAN Single Frame into (sf_len, payload)."""
    if len(can_data) < 2:
        raise ISOTPError("CAN frame too short for ISO-TP PCI byte.")
    pci = can_data[0]
    frame_type = (pci >> 4) & 0x0F
    if frame_type != 0x0:
        raise ISOTPError(
            f"Only Single-Frame ISO-TP (type 0x0) is implemented; got type 0x{frame_type:X}."
        )
    sf_len = pci & 0x0F
    if not (1 <= sf_len <= MAX_SF_LEN) or (1 + sf_len) > len(can_data):
        raise ISOTPError(f"Invalid ISO-TP Single-Frame length: {sf_len}.")
    return sf_len, bytes(can_data[1 : 1 + sf_len])