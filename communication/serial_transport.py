"""Live Hardware Serial Transport (Mode C) with real PySerial port discovery."""

from collections import deque
from dataclasses import dataclass
import json
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Deque, Dict, List, Optional

import serial
from serial.tools import list_ports

from communication.can_decoder import (
    CANProtocolError,
    decode_bms_frame,
    decode_vcu_frame,
)
from communication.transport_base import TransportBase, TransportBatch
from config.can_protocol import (
    BMSStatus,
    CAN_ID_BMS_STATUS,
    CAN_ID_VCU_STATUS,
    DTC_CATALOG,
    VCUState,
)
from config.settings import (
    DEFAULT_SERIAL_BAUDRATE,
    MODE_HARDWARE,
    SERIAL_PROTOCOL_VERSION,
    SERIAL_TIMEOUT_SEC,
)
from core.models import BMSTelemetry, CANFrame, DTCRecord, VCUStatus


@dataclass
class SerialPortInfo:
    device: str
    description: str
    hwid: str


# COM-port enumeration can be slow on Windows when Bluetooth and USB devices
# are both present. Cache the result briefly; the Hardware page can force a scan.
_PORT_CACHE_LOCK = threading.Lock()
_PORT_CACHE: List[SerialPortInfo] = []
_PORT_CACHE_AT = 0.0
_PORT_CACHE_VALID = False
_PORT_CACHE_TTL_SEC = 1.5


def discover_serial_ports(force_refresh: bool = False) -> List[SerialPortInfo]:
    """Enumerate OS serial ports with a short cache to avoid repeated slow scans."""
    global _PORT_CACHE, _PORT_CACHE_AT, _PORT_CACHE_VALID
    now = time.monotonic()
    with _PORT_CACHE_LOCK:
        if (
            not force_refresh
            and _PORT_CACHE_VALID
            and (now - _PORT_CACHE_AT) < _PORT_CACHE_TTL_SEC
        ):
            return list(_PORT_CACHE)

        ports: List[SerialPortInfo] = []
        try:
            for p in list_ports.comports():
                ports.append(
                    SerialPortInfo(
                        device=p.device,
                        description=p.description or "Unknown Serial Device",
                        hwid=p.hwid or "",
                    )
                )
        except Exception:
            # Keep the UI responsive if Windows temporarily cannot enumerate ports.
            ports = list(_PORT_CACHE)

        _PORT_CACHE = sorted(ports, key=lambda x: x.device)
        _PORT_CACHE_AT = now
        _PORT_CACHE_VALID = True
        return list(_PORT_CACHE)


def _serial_port_score(port: SerialPortInfo) -> int:
    """Score likely USB-UART adapters; Bluetooth COM ports are never auto-picked."""
    desc = (port.description or "").lower()
    hwid = (port.hwid or "").lower()
    text = f"{desc} {hwid}"
    if "bluetooth" in text or "bthenum" in text:
        return -100

    score = 0
    hints = (
        ("ch9102", 120),
        ("usb-enhanced-serial", 120),
        ("1a86:55d4", 120),
        ("ch340", 110),
        ("cp210", 105),
        ("silicon labs", 100),
        ("10c4:ea60", 100),
        ("ftdi", 85),
        ("0403:6001", 85),
        ("wch", 80),
    )
    for hint, value in hints:
        if hint in text:
            score = max(score, value)
    return score


def select_preferred_serial_port(
    ports: Optional[List[SerialPortInfo]] = None,
    preferred: Optional[str] = None,
) -> Optional[SerialPortInfo]:
    """Choose the most likely USB-UART device without selecting Bluetooth COM ports."""
    available = list(ports if ports is not None else discover_serial_ports())
    if preferred:
        for item in available:
            if item.device.lower() == preferred.lower() and _serial_port_score(item) >= 0:
                return item

    scored = [( _serial_port_score(item), item) for item in available]
    eligible = [(score, item) for score, item in scored if score > 0]
    if eligible:
        eligible.sort(key=lambda pair: (-pair[0], pair[1].device))
        return eligible[0][1]

    # Safe fallback: only auto-select an unambiguous non-Bluetooth serial device.
    non_bluetooth = [item for score, item in scored if score >= 0]
    if len(non_bluetooth) == 1:
        return non_bluetooth[0]
    return None


class SerialTransport(TransportBase):
    """
    Non-blocking USB Serial transport for ESP32 CAN Bridge (Mode C).
    Reports exact link state and never falls back silently to simulated values.
    """

    def __init__(
        self,
        port: str = "",
        baudrate: int = DEFAULT_SERIAL_BAUDRATE,
        timeout: float = SERIAL_TIMEOUT_SEC,
        api_base_url: str = "http://192.168.4.1",
    ) -> None:
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.api_base_url = api_base_url.rstrip("/")

        self._ser: Optional[serial.Serial] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._port_alive: bool = False

        self._rx_frames: Deque[CANFrame] = deque(maxlen=1000)
        # The current ESP32 firmware streams aggregate JSON summaries rather than
        # individual CAN frames. Keep a bounded, truthful history for the Live CAN
        # Monitor so the hardware page can show activity without fabricating frames.
        self._summary_history: Deque[Dict[str, Any]] = deque(maxlen=1000)
        self._pending_bms: Optional[BMSTelemetry] = None
        self._pending_vcu: Optional[VCUStatus] = None
        self._pending_dtcs: Deque[DTCRecord] = deque(maxlen=100)
        self._errors: Deque[str] = deque(maxlen=200)
        self.connection_logs: Deque[str] = deque(maxlen=250)

        # Live hardware counters & 8-step verification flags
        self.serial_rx_records: int = 0
        self.serial_parse_errors: int = 0
        self.can_rx_count: int = 0
        self.can_tx_count: int = 0

        self.esp32_firmware_id: Optional[str] = None
        self.protocol_version_seen: Optional[str] = None
        # The current ESP32 firmware sends summary JSON without a formal HELLO/version.
        self.telemetry_schema_seen: bool = False
        self.last_telemetry_ts: Optional[float] = None
        self.can_initialized: bool = False
        self.stm32_responding: bool = False
        self.bms_seen: bool = False
        self.bms_vcu_loop_ok: bool = False
        self.last_valid_frame_ts: Optional[float] = None

        # Real CAN controller health fields (None until reported by hardware)
        self.can_tec: Optional[int] = None
        self.can_rec: Optional[int] = None
        self.can_bus_state: Optional[str] = None
        self.can_bus_error_count: Optional[int] = None
        self.can_fifo_overruns: Optional[int] = None
        self.last_disconnect_reason: Optional[str] = None

    @property
    def mode(self) -> str:
        return MODE_HARDWARE

    def _log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.connection_logs.append(f"[{ts}] {msg}")

    def is_connected(self) -> bool:
        """True only while the physical COM port is open and the reader thread is healthy."""
        return self._port_alive and self._ser is not None and self._ser.is_open

    def is_end_to_end_verified(self) -> bool:
        """True when fresh ESP32 summary telemetry confirms the physical BMS↔VCU path.

        This is deliberately independent of the optional formal Serial Protocol v1.0
        handshake gate: the installed firmware does not advertise that version, but
        its live summary can still report TX-success and valid VCU responses.
        """
        steps = self.get_link_verification_steps()
        return bool(steps and steps[-1]["passed"])

    def get_link_status_label(self) -> str:
        """Describe the physical link without implying formal protocol certification."""
        if not self.is_connected():
            return "DISCONNECTED"
        if self.is_end_to_end_verified():
            return "CAN PATH VERIFIED (SUMMARY)"
        return "SERIAL OPEN (AWAITING CAN)"

    def get_summary_history(self, limit: int = 250) -> List[Dict[str, Any]]:
        """Return recent ESP32 aggregate telemetry snapshots, newest last.

        These are JSON summary records, not raw CAN frames. A shallow copy keeps
        the reader thread's bounded history private from UI code.
        """
        safe_limit = max(1, min(int(limit), 1000))
        with self._lock:
            return [dict(item) for item in list(self._summary_history)[-safe_limit:]]

    def get_link_verification_steps(self) -> List[Dict[str, Any]]:
        """Return the shared eight-gate view used by the header and Hardware page.

        Gate 4 is the formal Serial Protocol v1.0 check. The current ESP32 sketch
        emits untyped aggregate JSON and therefore leaves that gate pending. Gate 8
        verifies the actual BMS↔VCU path from fresh ESP32-reported TX/RX/link evidence;
        it does not claim that raw CAN frames were streamed to the host.
        """
        ports = discover_serial_ports()
        selected_port_found = any(
            p.device.lower() == self.port.lower() for p in ports
        ) if self.port else False
        port_open = self.is_connected()
        telemetry_seen = self.telemetry_schema_seen
        telemetry_fresh = (
            self.last_telemetry_ts is not None
            and (time.time() - self.last_telemetry_ts) <= 2.0
        )
        protocol_ok = self.protocol_version_seen == SERIAL_PROTOCOL_VERSION
        tx_seen = self.can_initialized and self.can_tx_count > 0
        rx_seen = self.can_rx_count > 0
        bms_seen = self.bms_seen
        stm32_ok = self.stm32_responding

        # The formal protocol-version gate is intentionally not part of this
        # physical data-path predicate. The current untyped summary gives independent
        # evidence of BMS TX success and a fresh VCU 0x181 response.
        e2e_ok = all([
            selected_port_found, port_open, telemetry_seen, telemetry_fresh,
            tx_seen, rx_seen, bms_seen, stm32_ok,
        ])

        return [
            {
                "step": 1,
                "name": "USB Device Discovery",
                "passed": selected_port_found,
                "detail": f"{self.port} detected" if selected_port_found else f"{self.port or 'No port'} not detected",
            },
            {
                "step": 2,
                "name": "ESP32 Serial Port Open",
                "passed": port_open,
                "detail": f"{self.port} @ {self.baudrate} bps" if port_open else "Port is not open",
            },
            {
                "step": 3,
                "name": "ESP32 Summary Telemetry",
                "passed": telemetry_seen,
                "detail": self.esp32_firmware_id or "Waiting for valid ESP32 summary JSON",
            },
            {
                "step": 4,
                "name": "Serial Protocol v1.0 Check",
                "passed": protocol_ok,
                "detail": f"Protocol v{self.protocol_version_seen} validated" if protocol_ok else f"Pending: current firmware does not advertise protocol v{SERIAL_PROTOCOL_VERSION}",
            },
            {
                "step": 5,
                "name": "CAN TX Success Evidence",
                "passed": tx_seen,
                "detail": f"ESP32 reports {self.can_tx_count:,} TX-success alerts; firmware is configured for 500 kbps" if tx_seen else "No TX-success evidence in current telemetry",
            },
            {
                "step": 6,
                "name": "BMS Telemetry (0x180)",
                "passed": bms_seen,
                "detail": "BMS values received in ESP32 summary JSON (raw 0x180 frame not streamed)" if bms_seen else "No valid BMS summary fields observed",
            },
            {
                "step": 7,
                "name": "STM32 VCU Response (0x181)",
                "passed": stm32_ok,
                "detail": f"ESP32 summary reports {self.can_rx_count:,} valid VCU responses" if stm32_ok else "ESP32 summary reports no recent 0x181 response",
            },
            {
                "step": 8,
                "name": "End-to-End CAN Path (Summary Evidence)",
                "passed": e2e_ok,
                "detail": "Fresh ESP32 summary confirms BMS TX and VCU response; raw CAN frames are not streamed to host" if e2e_ok else "Incomplete — inspect gates 1–3 and 5–7",
            },
        ]

    def connect(self) -> bool:
        if not self.port:
            err = "No COM port selected."
            self._errors.append(err)
            self._log(f"[ERROR] {err}")
            return False
        if self.is_connected():
            return True

        self._reset_link_flags()
        self.last_disconnect_reason = None

        try:
            self._ser = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                timeout=self.timeout,
                write_timeout=0.5,
            )
            self._port_alive = True
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._reader_loop,
                name=f"AutoCore-Serial-{self.port}",
                daemon=True,
            )
            self._thread.start()
            self._log(f"[SERIAL] Opened {self.port} at {self.baudrate} bps (8N1).")
            # This firmware identifies itself by its periodic summary JSON.
            # Do NOT write IDENTIFY over USB: the installed ESP32 sketch treats
            # incoming serial characters as fault-mode shortcuts.
            self._log("[SERIAL] Waiting for ESP32 summary telemetry; no serial command sent.")
            return True
        except serial.SerialException as exc:
            err = f"Failed to open {self.port}: {exc}"
            self._errors.append(err)
            self._log(f"[ERROR] {err}")
            self._port_alive = False
            self._ser = None
            return False

    def _reset_link_flags(self) -> None:
        # A new/disconnected USB session must not display stale summary snapshots
        # as if they were current hardware telemetry.
        self._summary_history.clear()
        self.esp32_firmware_id = None
        self.protocol_version_seen = None
        self.telemetry_schema_seen = False
        self.last_telemetry_ts = None
        self.can_initialized = False
        self.stm32_responding = False
        self.bms_seen = False
        self.bms_vcu_loop_ok = False
        self.can_tec = None
        self.can_rec = None
        self.can_bus_state = None
        self.can_bus_error_count = None
        self.can_fifo_overruns = None

    def disconnect(self) -> None:
        self._port_alive = False
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.6)
        self._thread = None
        if self._ser is not None:
            try:
                if self._ser.is_open:
                    self._ser.close()
                self._log(f"[SERIAL] Closed {self.port}.")
            except serial.SerialException as exc:
                self._log(f"[WARN] Close warning: {exc}")
        self._ser = None
        self._reset_link_flags()

    def _reader_loop(self) -> None:
        """Background thread reading newline-delimited JSONL records from ESP32."""
        while not self._stop_event.is_set() and self._ser is not None and self._ser.is_open:
            try:
                raw = self._ser.readline()
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                self._parse_jsonl_record(line)
            except (serial.SerialException, OSError) as exc:
                with self._lock:
                    self._port_alive = False
                    self.last_disconnect_reason = str(exc)
                    self._errors.append(f"Hardware link lost on {self.port}: {exc}")
                    self._log(f"[DISCONNECTED] USB/Serial link lost: {exc}")
                    self._reset_link_flags()
                try:
                    if self._ser is not None and self._ser.is_open:
                        self._ser.close()
                except Exception:
                    pass
                self._stop_event.set()
                break

    def _parse_jsonl_record(self, line: str) -> None:
        """Validate and parse a JSONL bridge record from ESP32."""
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                raise ValueError("JSON record must be an object.")
        except (json.JSONDecodeError, ValueError):
            # ESP32 prints human-readable startup banners before JSON telemetry.
            # Treat those as informational lines, not malformed JSON records.
            with self._lock:
                if line.startswith("{"):
                    self.serial_parse_errors += 1
                    self._log(f"[INVALID JSON] {line[:90]}")
                else:
                    self._log(f"[SERIAL INFO] {line[:120]}")
            return

        rec_type = str(obj.get("type", "")).upper()
        now = time.time()

        # Current installed ESP32 firmware emits an untyped summary record:
        # {mode,link,v,i,soc,bms,cnt,tx,txok,rx,txfail,txfailed,buserr,tec,
        #  state,flags,av,torque,acnt,vcnt}. Parse it without inventing CAN frames.
        if not rec_type and "mode" in obj:
            self._parse_summary_telemetry(obj, now)
            return

        with self._lock:
            self.serial_rx_records += 1

            if rec_type == "HELLO":
                self.esp32_firmware_id = str(obj.get("fw", "UNKNOWN"))
                self.protocol_version_seen = str(obj.get("proto", ""))
                self.can_initialized = bool(obj.get("can_ok", False))
                self.telemetry_schema_seen = True
                self.last_telemetry_ts = now
                self._log(
                    f"[FW] HELLO: fw={self.esp32_firmware_id} | "
                    f"proto={self.protocol_version_seen} | can_ok={self.can_initialized}"
                )

            elif rec_type == "HEALTH":
                self.can_tec = int(obj["tec"]) if "tec" in obj and obj["tec"] is not None else None
                self.can_rec = int(obj["rec"]) if "rec" in obj and obj["rec"] is not None else None
                self.can_bus_state = str(obj["bus_state"]) if obj.get("bus_state") else None
                self.can_fifo_overruns = (
                    int(obj["fifo_overrun"])
                    if "fifo_overrun" in obj and obj["fifo_overrun"] is not None
                    else None
                )
                self._log(
                    f"[HEALTH] TEC={self.can_tec}, REC={self.can_rec}, "
                    f"State={self.can_bus_state}, FIFO_Overrun={self.can_fifo_overruns}"
                )

            elif rec_type == "DTC":
                code = str(obj.get("code", "")).upper().strip()
                if code in DTC_CATALOG:
                    meta = DTC_CATALOG[code]
                    raw_id = obj.get("can_id")
                    arb_id = (
                        int(raw_id, 16)
                        if isinstance(raw_id, str)
                        else (int(raw_id) if raw_id is not None else None)
                    )
                    self._pending_dtcs.append(
                        DTCRecord(
                            code=code,
                            name=meta["name"],
                            severity=meta["severity"],
                            ecu=meta["ecu"],
                            active=bool(obj.get("active", True)),
                            occurrence_count=int(obj.get("count", 1)),
                            first_seen=now,
                            last_seen=now,
                            associated_can_id=arb_id,
                            data_source=MODE_HARDWARE,
                        )
                    )
                    self._log(f"[DTC] Received hardware DTC {code} (active={obj.get('active', True)})")

            elif rec_type == "CAN":
                try:
                    raw_id = obj["id"]
                    arb_id = int(raw_id, 16) if isinstance(raw_id, str) else int(raw_id)
                    data_bytes = bytes.fromhex(str(obj.get("data", "")).replace(" ", ""))
                except (KeyError, ValueError):
                    self.serial_parse_errors += 1
                    return

                direction = str(obj.get("dir", "RX")).upper()
                frame = CANFrame(
                    arbitration_id=arb_id,
                    data=data_bytes,
                    timestamp=now,
                    direction=direction,
                    data_source=MODE_HARDWARE,
                    status=str(obj.get("status", "OK")),
                )
                self._rx_frames.append(frame)
                self.last_valid_frame_ts = now
                if direction == "TX":
                    self.can_tx_count += 1
                else:
                    self.can_rx_count += 1

                if arb_id == CAN_ID_BMS_STATUS:
                    try:
                        self._pending_bms = decode_bms_frame(frame)
                        self.bms_seen = True
                    except CANProtocolError:
                        self.serial_parse_errors += 1
                elif arb_id == CAN_ID_VCU_STATUS:
                    try:
                        vcu = decode_vcu_frame(frame)
                        vcu.last_valid_rx_timestamp = now
                        self._pending_vcu = vcu
                        self.stm32_responding = True
                    except CANProtocolError:
                        self.serial_parse_errors += 1

                if self.bms_seen and self.stm32_responding:
                    self.bms_vcu_loop_ok = True

    def _parse_summary_telemetry(self, obj: Dict[str, Any], now: float) -> None:
        """Parse the installed ESP32 summary JSON into BMS/VCU domain models.

        This record contains aggregate telemetry and counters, not raw CAN frames.
        Therefore this method deliberately does not append CANFrame objects.
        """
        required = (
            "mode", "link", "v", "i", "soc", "bms", "cnt", "txok", "rx",
            "buserr", "tec", "state", "flags", "av", "torque", "acnt", "vcnt",
        )
        if any(key not in obj for key in required):
            with self._lock:
                self.serial_parse_errors += 1
                self._log("[TELEMETRY] Summary record missing required fields.")
            return

        try:
            link = int(obj["link"])
            voltage = float(obj["v"])
            current = float(obj["i"])
            soc = int(obj["soc"])
            bms_status_value = int(obj["bms"])
            bms_counter = int(obj["cnt"])
            tx_ok = int(obj["txok"])
            rx_count = int(obj["rx"])
            bus_errors = int(obj["buserr"])
            tec = int(obj["tec"])
            vcu_state_value = int(obj["state"])
            flags = int(obj["flags"])
            accepted_voltage = float(obj["av"])
            torque = int(obj["torque"])
            accepted_counter = int(obj["acnt"])
            vcu_counter = int(obj["vcnt"])
            mode = str(obj["mode"])

            numeric_floats = (voltage, current, accepted_voltage)
            if not all(math.isfinite(value) for value in numeric_floats):
                raise ValueError("non-finite voltage/current value")
            if link not in (0, 1):
                raise ValueError("link must be 0 or 1")
            if not (0 <= soc <= 100):
                raise ValueError("SOC is outside 0..100")
            if bms_status_value not in (0, 1, 2):
                raise ValueError("unknown BMS status")
            if vcu_state_value not in (0, 1, 2, 3):
                raise ValueError("unknown VCU state")
            for label, value in (("BMS counter", bms_counter), ("accepted counter", accepted_counter),
                                 ("VCU counter", vcu_counter)):
                if not 0 <= value <= 255:
                    raise ValueError(f"{label} is outside 0..255")
            if not 0 <= flags <= 255 or not 0 <= torque <= 255:
                raise ValueError("flags/torque byte is outside 0..255")
        except (TypeError, ValueError, OverflowError) as exc:
            with self._lock:
                self.serial_parse_errors += 1
                self._log(f"[TELEMETRY] Rejected summary record: {exc}")
            return

        try:
            bms_status = BMSStatus(bms_status_value)
            vcu_state = VCUState(vcu_state_value)
        except ValueError as exc:
            with self._lock:
                self.serial_parse_errors += 1
                self._log(f"[TELEMETRY] Unsupported enum value: {exc}")
            return

        bms = BMSTelemetry(
            voltage_v=voltage,
            current_a=current,
            soc_pct=soc,
            status=bms_status,
            rolling_counter=bms_counter,
            timestamp=now,
            data_source=MODE_HARDWARE,
        )
        vcu = VCUStatus(
            state=vcu_state,
            active_fault_flags=flags,
            last_accepted_voltage_v=accepted_voltage,
            simulated_torque_pct=torque,
            last_accepted_bms_counter=accepted_counter,
            vcu_rolling_counter=vcu_counter,
            # Current and SOC are not present in the 0x181 response summary.
            last_accepted_current_a=None,
            last_accepted_soc_pct=None,
            last_valid_rx_timestamp=now if link == 1 else None,
            timestamp=now,
            data_source=MODE_HARDWARE,
        )

        with self._lock:
            self.serial_rx_records += 1
            self.telemetry_schema_seen = True
            self.last_telemetry_ts = now
            self.esp32_firmware_id = "ESP32 summary telemetry detected (firmware ID not advertised)"
            # The current sketch does not announce a formal serial protocol version.
            self.protocol_version_seen = None
            self._pending_bms = bms
            self._pending_vcu = vcu
            self._summary_history.append({
                "timestamp": now,
                "mode": mode,
                "link": link,
                "voltage_v": voltage,
                "current_a": current,
                "soc_pct": soc,
                "bms_status": bms_status.name,
                "bms_counter": bms_counter,
                "tx_queued": int(obj.get("tx", 0) or 0),
                "tx_ok": tx_ok,
                "rx_count": rx_count,
                "tx_queue_fail": int(obj.get("txfail", 0) or 0),
                "tx_failed_alerts": int(obj.get("txfailed", 0) or 0),
                "bus_errors": bus_errors,
                "tec": tec,
                "vcu_state": vcu_state.name,
                "flags": flags,
                "accepted_voltage_v": accepted_voltage,
                "torque_pct": torque,
                "accepted_bms_counter": accepted_counter,
                "vcu_counter": vcu_counter,
                "last_vcu_age_ms": (
                    int(obj["lastVcuAgeMs"])
                    if obj.get("lastVcuAgeMs") is not None
                    else None
                ),
            })
            self.bms_seen = True
            self.stm32_responding = (link == 1)
            self.bms_vcu_loop_ok = self.bms_seen and self.stm32_responding
            # txok counts TWAI TX-success alerts; this is bus activity evidence,
            # not an asserted raw-frame capture or independent bitrate measurement.
            self.can_tx_count = tx_ok
            self.can_rx_count = rx_count
            self.can_initialized = tx_ok > 0
            self.can_tec = tec
            self.can_bus_error_count = bus_errors
            # This firmware reports counters, but not the TWAI controller state or REC.
            self.can_bus_state = None
            self._log(
                f"[TELEMETRY] mode={mode} BMS={voltage:.1f}V/{current:.1f}A/SOC={soc}% "
                f"VCU_link={link} TX_OK={tx_ok} VCU_RX={rx_count}"
            )

    def send_command(self, name: str, value: Any = None) -> bool:
        """Send only commands supported by the current ESP32 Wi-Fi API.

        Never write JSON command text to USB serial: this installed sketch reads
        raw serial characters as legacy fault shortcuts, which can trigger a mode.
        """
        command = str(name).upper().strip()

        if command == "IDENTIFY":
            self._log("[IDENTIFY] Passive identification uses incoming telemetry; no serial bytes sent.")
            return True

        if command == "RESET":
            mode_code = "n"
        elif command == "SET_MODE":
            requested = value
            if isinstance(requested, dict):
                requested = requested.get("mode", requested.get("fault", ""))
            requested_mode = str(requested).upper().strip().replace(" ", "_")
            mode_map = {
                "NORMAL": "n",
                "TIMEOUT": "t",
                "BMS_TIMEOUT": "t",
                "INVALID_VOLTAGE": "v",
                "COUNTER_ERROR": "c",
                "REPEAT_COUNTER": "c",
                "ROLLING_COUNTER": "c",
                "STALE_SEQUENCE": "s",
                "REPEATED_DATA": "s",
                "UNKNOWN_ID": "u",
                "UNKNOWN_CAN_ID": "u",
                "FLOOD": "f",
                "ABNORMAL_FREQUENCY": "f",
                "WARNING": "w",
                "BMS_WARNING": "w",
                "CRITICAL": "x",
                "BMS_CRITICAL": "x",
            }
            mode_code = mode_map.get(requested_mode)
            if mode_code is None:
                self._log(f"[UNSUPPORTED] ESP32 firmware does not support mode {requested_mode!r}.")
                return False
        else:
            self._log(f"[UNSUPPORTED] Command {command!r} is not implemented by the current ESP32 API.")
            return False

        url = f"{self.api_base_url}/api/command?{urllib.parse.urlencode({'mode': mode_code})}"
        request = urllib.request.Request(
            url,
            data=b"",
            headers={"Cache-Control": "no-store"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=2.0) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
            accepted = bool(isinstance(payload, dict) and payload.get("ok") is True)
            if accepted:
                self._log(f"[WIFI CMD] {command} -> ESP32 mode {mode_code!r} accepted.")
                return True
            self._log(f"[WIFI CMD] ESP32 rejected {command}: {payload!r}")
            return False
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            self._errors.append(f"Wi-Fi command failed ({command}): {exc}")
            self._log(f"[ERROR] Wi-Fi API command failed ({command}): {exc}")
            return False

    def _drain_batch(self) -> TransportBatch:
        with self._lock:
            frames = list(self._rx_frames)
            self._rx_frames.clear()
            bms = self._pending_bms
            vcu = self._pending_vcu
            self._pending_bms = None
            self._pending_vcu = None
            dtcs = list(self._pending_dtcs)
            self._pending_dtcs.clear()
            errs = list(self._errors)
            self._errors.clear()
        return TransportBatch(
            frames=frames,
            bms_telemetry=bms,
            vcu_status=vcu,
            dtc_events=dtcs,
            errors=errs,
        )

    def poll_events(self) -> TransportBatch:
        if not self.is_connected():
            msg = (
                f"Hardware disconnected ({self.last_disconnect_reason})."
                if self.last_disconnect_reason
                else "SerialTransport disconnected — no live hardware data."
            )
            return TransportBatch(errors=[msg])
        return self._drain_batch()