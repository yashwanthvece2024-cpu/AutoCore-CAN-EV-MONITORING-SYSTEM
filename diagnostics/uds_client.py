"""Project-defined UDS diagnostic subset (0x10, 0x22, 0x19) over 0x700 / 0x708."""

from dataclasses import dataclass, field
import struct
import time
from typing import Dict, Optional

import config.can_protocol as can_proto
from config.can_protocol import DTC_CATALOG, VCUState
from config.settings import MODE_SIMULATION
from core.event_manager import EventManager
from core.models import CANFrame
from diagnostics.isotp import ISOTPError, decode_single_frame, encode_single_frame

CAN_ID_DIAG_REQ: int = getattr(can_proto, "CAN_ID_DIAG_REQ", 0x700)
CAN_ID_DIAG_RESP: int = getattr(can_proto, "CAN_ID_DIAG_RESP", 0x708)

# Project-defined DIDs (NOT claimed OEM standard; [VERIFY] with STM32 firmware)
PROJECT_DIDS: Dict[int, str] = {
    0xF101: "VCU Operating State & Active Fault Flags (Project DID)",
    0xF102: "Last Accepted Battery Voltage — 0.1 V/bit (Project DID)",
    0xF103: "Simulated Torque Request & Last Accepted BMS Counter (Project DID)",
}

SESSION_SUBFUNCTIONS: Dict[int, str] = {
    0x01: "Default Diagnostic Session",
    0x03: "Extended Diagnostic Session",
}

NRC_DESCRIPTIONS: Dict[int, str] = {
    0x11: "Service Not Supported",
    0x12: "Sub-Function Not Supported",
    0x13: "Incorrect Message Length or Invalid Format",
    0x31: "Request Out Of Range",
}


@dataclass
class UDSExchangeRecord:
    """Single audited diagnostic request/response transaction."""
    timestamp: float
    service_name: str
    req_id_hex: str
    req_hex: str
    resp_id_hex: str
    resp_hex: str
    positive: bool
    status_label: str
    decoded_summary: str
    rtt_ms: Optional[float]
    data_source: str
    parsed_fields: Dict[str, str] = field(default_factory=dict)


class UDSClient:
    """
    Implements the project-defined UDS subset (0x10, 0x22, 0x19) over
    Single-Frame ISO-TP on CAN IDs 0x700 (request) and 0x708 (response).
    """

    def __init__(self, event_manager: EventManager) -> None:
        self.em = event_manager
        self.active_session: int = 0x01

    @staticmethod
    def build_request_payload(service_id: int, param: int) -> bytes:
        if service_id == 0x10:
            return bytes([0x10, param & 0xFF])
        if service_id == 0x22:
            return bytes([0x22, (param >> 8) & 0xFF, param & 0xFF])
        if service_id == 0x19:
            return bytes([0x19, param & 0xFF])
        raise ValueError(f"Unsupported UDS service ID: 0x{service_id:02X}")

    def send_request(self, service_id: int, param: int, timeout_ms: int = 1000) -> UDSExchangeRecord:
        """Build, frame, and dispatch a UDS request; never fabricates hardware responses."""
        t0 = time.perf_counter()
        wall_now = time.time()
        mode = self.em.transport.mode
        svc_names = {
            0x10: "0x10 Diagnostic Session Control",
            0x22: "0x22 Read Data By Identifier",
            0x19: "0x19 Read DTC Information",
        }
        svc_label = svc_names.get(service_id, f"0x{service_id:02X}")

        uds_req = self.build_request_payload(service_id, param)
        req_can_bytes = encode_single_frame(uds_req)
        req_hex = " ".join(f"{b:02X}" for b in req_can_bytes)

        if not self.em.transport.is_connected():
            return UDSExchangeRecord(
                timestamp=wall_now,
                service_name=svc_label,
                req_id_hex=f"0x{CAN_ID_DIAG_REQ:03X}",
                req_hex=req_hex,
                resp_id_hex=f"0x{CAN_ID_DIAG_RESP:03X}",
                resp_hex="—",
                positive=False,
                status_label="DISCONNECTED",
                decoded_summary="Transport is disconnected; request not transmitted.",
                rtt_ms=None,
                data_source=mode,
            )

        tx_frame = CANFrame(
            arbitration_id=CAN_ID_DIAG_REQ,
            data=req_can_bytes,
            timestamp=wall_now,
            direction="TX",
            data_source=mode,
            status="DIAG_REQ",
        )
        self.em.can_frames.append(tx_frame)

        # Live Hardware Mode: forward via ESP32 serial bridge; never simulate STM32 reply
        if mode != MODE_SIMULATION:
            sent = self.em.transport.send_command(
                "UDS_REQ",
                {"id": f"0x{CAN_ID_DIAG_REQ:03X}", "data": req_hex, "timeout_ms": timeout_ms},
            )
            rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return UDSExchangeRecord(
                timestamp=wall_now,
                service_name=svc_label,
                req_id_hex=f"0x{CAN_ID_DIAG_REQ:03X}",
                req_hex=req_hex,
                resp_id_hex=f"0x{CAN_ID_DIAG_RESP:03X}",
                resp_hex="AWAITING 0x708",
                positive=False,
                status_label="TX_SENT_NO_HW_RESP" if sent else "TX_FAILED",
                decoded_summary=(
                    "Request forwarded to ESP32 serial bridge; awaiting physical STM32 0x708 response [NEEDS HARDWARE]."
                    if sent
                    else "Failed to transmit UDS request over serial link."
                ),
                rtt_ms=rtt_ms,
                data_source=mode,
            )

        # Simulation Mode: deterministic simulated STM32 UDS responder
        uds_resp = self._simulate_stm32_response(service_id, param)
        resp_can_bytes = encode_single_frame(uds_resp)
        rtt_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        rx_frame = CANFrame(
            arbitration_id=CAN_ID_DIAG_RESP,
            data=resp_can_bytes,
            timestamp=time.time(),
            direction="RX",
            data_source=MODE_SIMULATION,
            status="DIAG_RESP",
        )
        self.em.can_frames.append(rx_frame)

        return self._decode_response(
            wall_now=wall_now,
            svc_label=svc_label,
            req_hex=req_hex,
            resp_can_bytes=resp_can_bytes,
            rtt_ms=rtt_ms,
            data_source=MODE_SIMULATION,
        )

    def _simulate_stm32_response(self, service_id: int, param: int) -> bytes:
        vcu = self.em.latest_vcu
        if service_id == 0x10:
            if param in SESSION_SUBFUNCTIONS:
                self.active_session = param
                return bytes([0x50, param, 0x00, 0x32, 0x01, 0xF4])
            return bytes([0x7F, 0x10, 0x12])

        if service_id == 0x22:
            if param == 0xF101:
                state_val = int(vcu.state) if vcu else int(VCUState.INIT)
                flags_val = vcu.active_fault_flags if vcu else 0
                return bytes([0x62, 0xF1, 0x01, state_val & 0xFF, flags_val & 0xFF])
            if param == 0xF102:
                raw_v = int(round((vcu.last_accepted_voltage_v if vcu else 0.0) * 10.0))
                return bytes([0x62, 0xF1, 0x02]) + struct.pack("<H", raw_v)
            if param == 0xF103:
                torque = vcu.simulated_torque_pct if vcu else 0
                bms_cnt = vcu.last_accepted_bms_counter if vcu else 0
                return bytes([0x62, 0xF1, 0x03, torque & 0xFF, bms_cnt & 0xFF])
            return bytes([0x7F, 0x22, 0x31])

        if service_id == 0x19:
            if param == 0x02:
                active = self.em.dtc_manager.get_active_dtcs()
                if not active:
                    return bytes([0x59, 0x02, 0x00])
                first_num = int(active[0].code[-4:], 16)
                return bytes([0x59, 0x02, len(active) & 0xFF]) + struct.pack(">H", first_num)
            return bytes([0x7F, 0x19, 0x12])

        return bytes([0x7F, service_id & 0xFF, 0x11])

    def _decode_response(
        self,
        wall_now: float,
        svc_label: str,
        req_hex: str,
        resp_can_bytes: bytes,
        rtt_ms: float,
        data_source: str,
    ) -> UDSExchangeRecord:
        resp_hex = " ".join(f"{b:02X}" for b in resp_can_bytes)
        try:
            _, payload = decode_single_frame(resp_can_bytes)
        except ISOTPError as exc:
            return UDSExchangeRecord(
                timestamp=wall_now,
                service_name=svc_label,
                req_id_hex=f"0x{CAN_ID_DIAG_REQ:03X}",
                req_hex=req_hex,
                resp_id_hex=f"0x{CAN_ID_DIAG_RESP:03X}",
                resp_hex=resp_hex,
                positive=False,
                status_label="ISOTP_ERROR",
                decoded_summary=str(exc),
                rtt_ms=rtt_ms,
                data_source=data_source,
            )

        sid = payload[0]
        parsed: Dict[str, str] = {}

        if sid == 0x7F and len(payload) >= 3:
            req_sid, nrc = payload[1], payload[2]
            nrc_txt = NRC_DESCRIPTIONS.get(nrc, "Unknown NRC")
            parsed["Rejected Service"] = f"0x{req_sid:02X}"
            parsed["Negative Response Code"] = f"0x{nrc:02X} ({nrc_txt})"
            return UDSExchangeRecord(
                timestamp=wall_now,
                service_name=svc_label,
                req_id_hex=f"0x{CAN_ID_DIAG_REQ:03X}",
                req_hex=req_hex,
                resp_id_hex=f"0x{CAN_ID_DIAG_RESP:03X}",
                resp_hex=resp_hex,
                positive=False,
                status_label=f"NRC 0x{nrc:02X}",
                decoded_summary=f"Negative Response (0x7F): {nrc_txt}",
                rtt_ms=rtt_ms,
                data_source=data_source,
                parsed_fields=parsed,
            )

        if sid == 0x50 and len(payload) >= 2:
            sub = payload[1]
            sess_name = SESSION_SUBFUNCTIONS.get(sub, f"0x{sub:02X}")
            parsed["Response Service"] = "0x50 DiagnosticSessionControl Positive"
            parsed["Active Session"] = f"{sess_name} (0x{sub:02X})"
            summary = (
                f"Session Control -> {sess_name} [SIMULATED]"
                if data_source == MODE_SIMULATION
                else f"Session Control -> {sess_name}"
            )
            return UDSExchangeRecord(
                timestamp=wall_now,
                service_name=svc_label,
                req_id_hex=f"0x{CAN_ID_DIAG_REQ:03X}",
                req_hex=req_hex,
                resp_id_hex=f"0x{CAN_ID_DIAG_RESP:03X}",
                resp_hex=resp_hex,
                positive=True,
                status_label="OK (0x50)",
                decoded_summary=summary,
                rtt_ms=rtt_ms,
                data_source=data_source,
                parsed_fields=parsed,
            )

        if sid == 0x62 and len(payload) >= 5:
            did = (payload[1] << 8) | payload[2]
            parsed["DID"] = f"0x{did:04X} ({PROJECT_DIDS.get(did, 'Unknown')})"
            if did == 0xF101:
                try:
                    st_name = VCUState(payload[3]).name
                except ValueError:
                    st_name = f"UNKNOWN({payload[3]})"
                parsed["VCU State"] = st_name
                parsed["Active Fault Flags"] = f"0x{payload[4]:02X}"
                summary = f"DID 0xF101: State={st_name}, Flags=0x{payload[4]:02X}"
            elif did == 0xF102:
                raw_v = struct.unpack("<H", payload[3:5])[0]
                v_val = round(raw_v * 0.1, 1)
                parsed["Accepted Voltage"] = f"{v_val:.1f} V (Raw 0x{raw_v:04X})"
                summary = f"DID 0xF102: Last Accepted Voltage = {v_val:.1f} V"
            elif did == 0xF103:
                parsed["Simulated Torque"] = f"{payload[3]} %"
                parsed["Last Accepted BMS Counter"] = str(payload[4])
                summary = f"DID 0xF103: Torque={payload[3]}%, BMS Cnt={payload[4]}"
            else:
                summary = f"DID 0x{did:04X}: Raw {payload[3:].hex().upper()}"

            return UDSExchangeRecord(
                timestamp=wall_now,
                service_name=svc_label,
                req_id_hex=f"0x{CAN_ID_DIAG_REQ:03X}",
                req_hex=req_hex,
                resp_id_hex=f"0x{CAN_ID_DIAG_RESP:03X}",
                resp_hex=resp_hex,
                positive=True,
                status_label="OK (0x62)",
                decoded_summary=summary,
                rtt_ms=rtt_ms,
                data_source=data_source,
                parsed_fields=parsed,
            )

        if sid == 0x59 and len(payload) >= 3:
            count = payload[2]
            parsed["Active DTC Count"] = str(count)
            if count > 0 and len(payload) >= 5:
                dtc_num = struct.unpack(">H", payload[3:5])[0]
                code = f"C0{dtc_num:04X}"
                desc = DTC_CATALOG.get(code, {}).get("name", "Project DTC")
                parsed["First Active DTC"] = f"{code} — {desc}"
                summary = f"Read DTC (0x02): {count} active — {code}"
            else:
                parsed["First Active DTC"] = "None"
                summary = "Read DTC (0x02): 0 active DTCs"

            return UDSExchangeRecord(
                timestamp=wall_now,
                service_name=svc_label,
                req_id_hex=f"0x{CAN_ID_DIAG_REQ:03X}",
                req_hex=req_hex,
                resp_id_hex=f"0x{CAN_ID_DIAG_RESP:03X}",
                resp_hex=resp_hex,
                positive=True,
                status_label="OK (0x59)",
                decoded_summary=summary,
                rtt_ms=rtt_ms,
                data_source=data_source,
                parsed_fields=parsed,
            )

        return UDSExchangeRecord(
            timestamp=wall_now,
            service_name=svc_label,
            req_id_hex=f"0x{CAN_ID_DIAG_REQ:03X}",
            req_hex=req_hex,
            resp_id_hex=f"0x{CAN_ID_DIAG_RESP:03X}",
            resp_hex=resp_hex,
            positive=False,
            status_label="UNEXPECTED",
            decoded_summary=f"Unrecognized response SID 0x{sid:02X}",
            rtt_ms=rtt_ms,
            data_source=data_source,
        )