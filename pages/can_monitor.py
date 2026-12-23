"""PAGE 02 — Live CAN Monitor (Industrial CAN Analyser) for AutoCore-CAN EV."""

from collections import defaultdict
from datetime import datetime
import struct
from typing import Dict, List, Optional, Tuple
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import config.can_protocol as can_proto
from communication.can_decoder import describe_frame
from config.can_protocol import (
    BMSStatus,
    CAN_ID_BMS_STATUS,
    CAN_ID_VCU_STATUS,
    KNOWN_CAN_IDS,
    VCUState,
)
from core.event_manager import EventManager
from core.models import CANFrame
from core.ui_theme import apply_dark_plotly_layout
from database.repositories import AutoCoreRepository

CAN_ID_DIAG_REQ: int = getattr(can_proto, "CAN_ID_DIAG_REQ", 0x700)
CAN_ID_DIAG_RESP: int = getattr(can_proto, "CAN_ID_DIAG_RESP", 0x708)
CAN_BITRATE_BPS = 500_000  # Locked Classical CAN 2.0 bitrate (500 kbps)


def _is_standard_11bit_id(arb_id: int) -> bool:
    return 0x000 <= arb_id <= 0x7FF


def _classify_frame_status(frame: CANFrame) -> Tuple[bool, str]:
    """Return (is_abnormal, human_status_label) for each CAN frame."""
    if not _is_standard_11bit_id(frame.arbitration_id):
        return True, "⚠ ABNORMAL (INVALID_11BIT_ID)"
    if frame.arbitration_id not in KNOWN_CAN_IDS:
        return True, "⚠ ABNORMAL (UNKNOWN_ID)"
    if frame.status not in ("OK", "DIAG_REQ", "DIAG_RESP"):
        return True, f"⚠ ABNORMAL ({frame.status})"
    if frame.arbitration_id == CAN_ID_VCU_STATUS and len(frame.data) >= 2 and frame.data[1] != 0:
        return True, f"⚠ ABNORMAL (VCU_FLAGS_0x{frame.data[1]:02X})"
    if frame.arbitration_id == CAN_ID_BMS_STATUS and len(frame.data) >= 6 and frame.data[5] != 0:
        return True, f"⚠ ABNORMAL (BMS_STATUS_{frame.data[5]})"
    if frame.arbitration_id in (CAN_ID_DIAG_REQ, CAN_ID_DIAG_RESP):
        return False, "✓ OK • DIAG"
    return False, "✓ OK • NORMAL"


def _extract_counter(frame: CANFrame) -> str:
    """Extract rolling counter byte defined by the locked 0x180 / 0x181 protocol."""
    if frame.arbitration_id == CAN_ID_BMS_STATUS and len(frame.data) >= 7:
        return str(frame.data[6])
    if frame.arbitration_id == CAN_ID_VCU_STATUS and len(frame.data) >= 7:
        return str(frame.data[5])
    return "—"


def _compute_per_id_timing(frames: List[CANFrame]) -> Tuple[Dict[int, float], List[Optional[float]]]:
    """Compute frequency (Hz) and inter-arrival time (ms) independently per CAN ID."""
    last_ts_by_id: Dict[int, float] = {}
    ts_list_by_id: Dict[int, List[float]] = defaultdict(list)
    iats_ms: List[Optional[float]] = []

    for f in frames:
        prev = last_ts_by_id.get(f.arbitration_id)
        if prev is not None and f.timestamp >= prev:
            iats_ms.append(round((f.timestamp - prev) * 1000.0, 1))
        else:
            iats_ms.append(None)
        last_ts_by_id[f.arbitration_id] = f.timestamp
        ts_list_by_id[f.arbitration_id].append(f.timestamp)

    freqs_hz: Dict[int, float] = {}
    for arb_id, ts_list in ts_list_by_id.items():
        recent = ts_list[-30:]
        if len(recent) < 2:
            freqs_hz[arb_id] = 0.0
        else:
            span = recent[-1] - recent[0]
            freqs_hz[arb_id] = round((len(recent) - 1) / span, 1) if span > 1e-6 else 0.0

    return freqs_hz, iats_ms


def _estimate_host_bus_metrics(frames: List[CANFrame]) -> Tuple[float, float]:
    """
    Calculate host-observed message rate (msg/s) and a Classical CAN 2.0A
    bit-usage estimate over the last 2 s (47 overhead bits + 8*DLC data bits,
    excluding dynamic bit-stuffing).
    """
    if len(frames) < 2:
        return 0.0, 0.0
    latest_ts = frames[-1].timestamp
    window = [f for f in frames if (latest_ts - f.timestamp) <= 2.0]
    if len(window) < 2:
        return 0.0, 0.0
    span_s = max(0.25, window[-1].timestamp - window[0].timestamp)
    msg_per_s = len(window) / span_s
    total_bits = sum(47 + (8 * f.dlc) for f in window)
    load_pct = ((total_bits / span_s) / CAN_BITRATE_BPS) * 100.0
    return round(msg_per_s, 1), round(load_pct, 2)


def _build_traffic_rate_chart(frames: List[CANFrame]) -> go.Figure:
    """Build the dark cyan CAN Bus Frequency & Traffic Rate area chart."""
    buckets: Dict[int, int] = defaultdict(int)
    for f in frames[-600:]:
        buckets[int(f.timestamp)] += 1

    secs = sorted(buckets.keys())[-30:]
    x_lbl = [datetime.fromtimestamp(s).strftime("%H:%M:%S") for s in secs]
    y_vals = [buckets[s] for s in secs]

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=x_lbl,
            y=y_vals,
            mode="lines",
            name="Traffic Rate",
            line=dict(color="#31C8D2", width=2.4, shape="spline"),
            fill="tozeroy",
            fillcolor="rgba(49, 200, 210, 0.16)",
        )
    )
    apply_dark_plotly_layout(fig, height=215, y_title="msg/s")
    fig.update_layout(
        showlegend=False,
        margin=dict(l=44, r=14, t=8, b=28),
        yaxis=dict(rangemode="tozero", ticksuffix=" "),
    )
    return fig




def _counter_delta(previous: Optional[int], current: int) -> Optional[int]:
    """Return a uint32 counter delta, accounting for a single wraparound."""
    if previous is None:
        return None
    if current >= previous:
        return current - previous
    return (1 << 32) - previous + current


def _render_summary_evidence_monitor(records: List[dict]) -> None:
    """Render actual ESP32 JSON summaries when individual CAN frames are absent.

    The current bench firmware does not stream raw CAN payloads to USB. This view
    intentionally labels the records as aggregate evidence and never constructs
    synthetic CANFrame objects or estimates raw bus load from summary counters.
    """
    if not records:
        st.info("No ESP32 summary telemetry has been received yet. Check Hardware & Link and COM5.")
        return

    latest = records[-1]
    latest_age_ms = max(0.0, (datetime.now().timestamp() - float(latest["timestamp"])) * 1000.0)
    vcu_link_text = "RECENT RESPONSE" if int(latest.get("link", 0)) == 1 else "NO RECENT RESPONSE"
    vcu_link_color = "#22C58B" if int(latest.get("link", 0)) == 1 else "#EF5350"

    st.markdown("#### Live ESP32 Summary Evidence (USB Serial)")
    st.info(
        "Your current ESP32 firmware streams aggregate JSON telemetry, not individual CAN frames. "
        "This page therefore shows the real summary records received from the ESP32. "
        "Raw CAN IDs, DLC, payload bytes, per-frame direction, and host-measured bus load "
        "are unavailable until firmware explicitly streams each CAN frame."
    )

    c1, c2, c3, c4 = st.columns(4, gap="small")
    c1.metric("BMS Voltage", f"{float(latest['voltage_v']):.1f} V")
    c2.metric("BMS Current", f"{float(latest['current_a']):.1f} A")
    c3.metric("BMS SOC", f"{int(latest['soc_pct'])}%")
    c4.metric("VCU State", str(latest.get("vcu_state", "UNKNOWN")))

    d1, d2, d3, d4 = st.columns(4, gap="small")
    d1.metric("TX Success Alerts", f"{int(latest.get('tx_ok', 0)):,}")
    d2.metric("VCU RX Responses", f"{int(latest.get('rx_count', 0)):,}")
    d3.metric("VCU Link", vcu_link_text)
    d4.metric("Latest Summary Age", f"{latest_age_ms:.0f} ms")

    rows: List[dict] = []
    previous_tx: Optional[int] = None
    previous_rx: Optional[int] = None
    for record in records:
        tx_ok = int(record.get("tx_ok", 0))
        rx_count = int(record.get("rx_count", 0))
        tx_delta = _counter_delta(previous_tx, tx_ok)
        rx_delta = _counter_delta(previous_rx, rx_count)
        age = record.get("last_vcu_age_ms")
        if age is None:
            age_text = "Fresh (exact age not in USB record)" if int(record.get("link", 0)) else "No response"
        elif int(age) == 0xFFFFFFFF:
            age_text = "Never received"
        else:
            age_text = f"{int(age)} ms"
        rows.append({
            "Time": datetime.fromtimestamp(float(record["timestamp"])).strftime("%H:%M:%S.%f")[:-3],
            "Mode": str(record.get("mode", "?")),
            "BMS Voltage (V)": round(float(record.get("voltage_v", 0.0)), 1),
            "BMS Current (A)": round(float(record.get("current_a", 0.0)), 1),
            "SOC (%)": int(record.get("soc_pct", 0)),
            "BMS Status": str(record.get("bms_status", "UNKNOWN")),
            "BMS Counter": int(record.get("bms_counter", 0)),
            "TX OK Total": tx_ok,
            "TX OK Δ": tx_delta if tx_delta is not None else "—",
            "VCU RX Total": rx_count,
            "VCU RX Δ": rx_delta if rx_delta is not None else "—",
            "VCU Link": "YES" if int(record.get("link", 0)) == 1 else "NO",
            "VCU State": str(record.get("vcu_state", "UNKNOWN")),
            "Fault Flags": f"0x{int(record.get('flags', 0)):02X}",
            "Accepted Voltage (V)": round(float(record.get("accepted_voltage_v", 0.0)), 1),
            "Torque (%)": int(record.get("torque_pct", 0)),
            "Accepted BMS Cnt": int(record.get("accepted_bms_counter", 0)),
            "VCU Counter": int(record.get("vcu_counter", 0)),
            "TX Queue Fail": int(record.get("tx_queue_fail", 0)),
            "TX Failed Alerts": int(record.get("tx_failed_alerts", 0)),
            "Bus Errors": int(record.get("bus_errors", 0)),
            "TEC": int(record.get("tec", 0)),
            "Last VCU Age": age_text,
        })
        previous_tx, previous_rx = tx_ok, rx_count

    frame = pd.DataFrame(list(reversed(rows)))
    search = st.text_input(
        "Search summary records",
        placeholder="Search mode, VCU state, flags, voltage, counters...",
        key="cm_summary_search",
    )
    shown = frame
    if search.strip():
        mask = frame.astype(str).apply(
            lambda column: column.str.contains(search.strip(), case=False, regex=False)
        ).any(axis=1)
        shown = frame[mask]

    e1, e2 = st.columns([1, 3], gap="small")
    with e1:
        st.download_button(
            "Export Summary CSV",
            data=shown.to_csv(index=False).encode("utf-8"),
            file_name=f"autocore_summary_log_{datetime.now().strftime('%H%M%S')}.csv",
            mime="text/csv",
            use_container_width=True,
            key="cm_summary_export",
        )
    with e2:
        st.caption(
            f"Showing {len(shown):,} of {len(frame):,} recent ESP32 summary records. "
            f"Stream refreshed by the serial reader; newest record age {latest_age_ms:.0f} ms."
        )
    st.dataframe(shown, use_container_width=True, hide_index=True, height=420)
    st.caption(
        "Evidence scope: these are ESP32 aggregate JSON snapshots. They are not individual "
        "0x180/0x181 raw frames, and TX/RX delta columns are changes in cumulative firmware counters."
    )


def _render_byte_inspector_card(frame: CANFrame) -> None:
    """Render the reference-style Selected Frame Detail Inspector with byte badges."""
    d = frame.data
    arb_id = frame.arbitration_id

    if arb_id == CAN_ID_BMS_STATUS and len(d) == 8:
        subtitle = f"BMS Generated Telemetry  •  Length: {frame.dlc} Bytes  •  Raw: {frame.payload_hex}"
        raw_v = struct.unpack("<H", d[0:2])[0]
        raw_i = struct.unpack("<h", d[2:4])[0]
        soc = d[4]
        try:
            st_name = BMSStatus(d[5]).name
        except ValueError:
            st_name = f"INVALID ({d[5]})"
        byte_rows = [
            ("#31C8D2", "Bytes 0-1", f"{d[0]:02X} {d[1]:02X}", f"0x{raw_v:04X} ({raw_v})", f"Voltage: {raw_v * 0.1:.1f} V (Scale: 0.1 V/bit)"),
            ("#2563EB", "Bytes 2-3", f"{d[2]:02X} {d[3]:02X}", f"0x{raw_i & 0xFFFF:04X} ({raw_i})", f"Current: {raw_i * 0.1:.1f} A (Scale: 0.1 A/bit)"),
            ("#22C58B", "Byte 4", f"{d[4]:02X}", f"0x{soc:02X} ({soc})", f"State of Charge (SOC): {soc} %"),
            ("#22C58B" if d[5] == 0 else "#F4B740", "Byte 5", f"{d[5]:02X}", f"0x{d[5]:02X} ({d[5]})", f"BMS Status: {d[5]} ({st_name})"),
            ("#A7B5C8", "Byte 6", f"{d[6]:02X}", f"0x{d[6]:02X} ({d[6]})", f"Rolling Counter: {d[6]}"),
            ("#64748B", "Byte 7", f"{d[7]:02X}", f"0x{d[7]:02X} ({d[7]})", "Reserved"),
        ]
    elif arb_id == CAN_ID_VCU_STATUS and len(d) == 8:
        subtitle = f"VCU Accepted Status  •  Length: {frame.dlc} Bytes  •  Raw: {frame.payload_hex}"
        try:
            vcu_st = VCUState(d[0]).name
        except ValueError:
            vcu_st = f"UNKNOWN ({d[0]})"
        raw_v = struct.unpack("<H", d[2:4])[0]
        byte_rows = [
            ("#22C58B" if d[0] == 1 else "#EF5350", "Byte 0", f"{d[0]:02X}", f"0x{d[0]:02X} ({d[0]})", f"VCU State: {vcu_st}"),
            ("#22C58B" if d[1] == 0 else "#EF5350", "Byte 1", f"{d[1]:02X}", f"0x{d[1]:02X} ({d[1]})", f"Active Fault Flags: 0x{d[1]:02X}"),
            ("#31C8D2", "Bytes 2-3", f"{d[2]:02X} {d[3]:02X}", f"0x{raw_v:04X} ({raw_v})", f"Last Accepted Voltage: {raw_v * 0.1:.1f} V (0.1 V/bit)"),
            ("#F4B740", "Byte 4", f"{d[4]:02X}", f"0x{d[4]:02X} ({d[4]})", f"Simulated Torque Request: {d[4]} %"),
            ("#A7B5C8", "Byte 5", f"{d[5]:02X}", f"0x{d[5]:02X} ({d[5]})", f"Last Accepted BMS Counter: {d[5]}"),
            ("#A7B5C8", "Byte 6", f"{d[6]:02X}", f"0x{d[6]:02X} ({d[6]})", f"VCU Rolling Counter: {d[6]}"),
            ("#64748B", "Byte 7", f"{d[7]:02X}", f"0x{d[7]:02X} ({d[7]})", "Reserved (Current/SOC not in 0x181)"),
        ]
    elif arb_id in (CAN_ID_DIAG_REQ, CAN_ID_DIAG_RESP) and len(d) >= 2:
        subtitle = f"Diagnostic Frame ({'Request' if arb_id == CAN_ID_DIAG_REQ else 'Response'})  •  Length: {frame.dlc} Bytes  •  Raw: {frame.payload_hex}"
        sf_len = d[0] & 0x0F
        uds_hex = " ".join(f"{b:02X}" for b in d[1 : 1 + min(sf_len, len(d) - 1)])
        byte_rows = [
            ("#31C8D2", "Byte 0", f"{d[0]:02X}", f"SF_DL={sf_len}", "ISO-TP Single Frame PCI"),
            ("#F4B740", f"Bytes 1-{sf_len}", uds_hex or "—", f"{sf_len} B", "UDS Service Payload"),
        ]
    else:
        subtitle = f"Unrecognized / Injected Frame  •  Length: {frame.dlc} Bytes  •  Raw: {frame.payload_hex}"
        byte_rows = [
            ("#EF5350", f"Byte {i}", f"{b:02X}", f"0x{b:02X} ({b})", "Raw unmapped payload byte")
            for i, b in enumerate(d)
        ]

    rows_html = "".join(
        f"""
        <div style="display:grid;grid-template-columns:76px 56px 128px 1fr;align-items:center;
                    gap:8px;padding:4px 0;font-family:monospace;font-size:0.79rem;
                    border-left:3px solid {accent};padding-left:9px;margin-bottom:4px;">
            <span style="color:#A7B5C8;">{label}</span>
            <span style="background:#13243B;border:1px solid #2A4365;border-radius:4px;
                         padding:1px 6px;color:#31C8D2;text-align:center;font-weight:700;">{hex_b}</span>
            <span style="color:#94A3B8;">&#8594; {raw_txt}</span>
            <span style="color:#F2F6FC;font-family:sans-serif;font-size:0.80rem;">&#8594; {meaning}</span>
        </div>
        """
        for accent, label, hex_b, raw_txt, meaning in byte_rows
    )

    footer_label = "SIMULATION DATA (SYNTHETIC)" if frame.data_source == "SIMULATION" else "LIVE HARDWARE DATA"
    st.markdown(
        f"""
        <div class="ac-card" style="min-height:305px;display:flex;flex-direction:column;justify-content:space-between;">
            <div>
                <div class="ac-card-title" style="margin-bottom:4px;">
                    <span>Selected Frame Detail Inspector ({frame.id_hex})</span>
                    <span style="font-size:0.70rem;font-family:monospace;color:#31C8D2;">{frame.direction} &middot; {datetime.fromtimestamp(frame.timestamp).strftime('%H:%M:%S.%f')[:-3]}</span>
                </div>
                <div style="font-size:0.74rem;color:#8592A6;font-family:monospace;margin-bottom:10px;">{subtitle}</div>
                {rows_html}
            </div>
            <div style="text-align:right;font-size:0.68rem;font-family:monospace;color:#64748B;margin-top:8px;">
                {footer_label}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render PAGE 02 — Live CAN Monitor matching the industrial reference layout."""
    st.markdown(
        '<div style="font-size:0.74rem;color:#8592A6;margin-bottom:2px;">'
        'ECU-in-the-Loop Validation Workstation / <span style="color:#A7B5C8;">Live CAN Monitor</span></div>'
        '<div style="font-size:1.35rem;font-weight:700;color:#F2F6FC;margin-bottom:8px;">02. Live CAN Monitor</div>',
        unsafe_allow_html=True,
    )

    frames = list(em.can_frames)
    summary_getter = getattr(em.transport, "get_summary_history", None)
    summary_records = summary_getter(limit=250) if callable(summary_getter) else []
    summary_only_mode = (not frames and bool(summary_records) and em.transport.mode == "HARDWARE")

    with st.expander("ℹ What is Live CAN Monitor & why is it important?", expanded=False):
        if summary_only_mode:
            st.markdown(
                "- **Available hardware data:** The installed ESP32 firmware streams aggregate JSON summaries over USB, including BMS values, TX-success totals, VCU RX totals, VCU state and counters.\n"
                "- **Important limitation:** It does not stream individual CAN frames, so raw ID/DLC/bytes/direction, per-frame timing and host-measured bus load cannot be displayed.\n"
                "- **How to use:** Review the recent summary log, compare cumulative TX/RX counter changes, search records, and export the summary evidence as CSV. No raw CAN frames are fabricated."
            )
        else:
            st.markdown(
                "- **Purpose:** Real-time Classical CAN 2.0 bus analyzer for individual frames between **ESP32 (BMS — `0x180`)** and **STM32 (VCU — `0x181`)**, when the active transport provides raw frame records.\n"
                "- **Why it matters:** Raw frames prove byte-level payload and timing behaviour for supported injected faults.\n"
                "- **How to use:** Filter by CAN ID or direction, toggle **Abnormal Frames Only**, inspect raw bytes, or export captured frame records as CSV."
            )

    if summary_only_mode:
        _render_summary_evidence_monitor(summary_records)
        return

    freqs_hz, iats_ms = _compute_per_id_timing(frames)
    rate_msg_s, est_load_pct = _estimate_host_bus_metrics(frames)

    annotated = []
    for f, iat in zip(frames, iats_ms):
        info = describe_frame(f)
        abn, status_lbl = _classify_frame_status(f)
        annotated.append((f, iat, info, abn, status_lbl))

    # =========================================================================
    # TOOLBAR ROW 1: CAN ID | Direction | Search Payload / ID / Signals
    # =========================================================================
    all_ids = sorted({f.id_hex for f in frames})
    r1c1, r1c2, r1c3 = st.columns([1.3, 1.0, 2.2], gap="small")
    with r1c1:
        id_options = ["All IDs"] + all_ids
        selected_id_choice = st.selectbox(
            "CAN ID",
            options=id_options,
            index=0,
            label_visibility="collapsed",
            key="cm_id_select",
        )
    with r1c2:
        dir_choice = st.selectbox(
            "Direction",
            options=["Direction: All (RX / TX)", "Direction: RX", "Direction: TX"],
            index=0,
            label_visibility="collapsed",
            key="cm_dir_select",
        )
    with r1c3:
        search_q = st.text_input(
            "Search",
            placeholder="🔍 Search payload, ID, signals (e.g. 0x180, 0x555, SAFE_STATE, 372)...",
            label_visibility="collapsed",
            key="cm_search_input",
        )

    # =========================================================================
    # TOOLBAR ROW 2: Pause | Resume | Clear | Export CSV | Abnormal Toggle | Stats Pill
    # =========================================================================
    r2_p, r2_r, r2_c, r2_e, r2_t, r2_s = st.columns([0.75, 0.80, 0.65, 0.90, 1.45, 2.25], gap="small")
    with r2_p:
        if st.button("⏸ Pause", use_container_width=True, disabled=em.is_paused, key="cm_btn_pause"):
            em.is_paused = True
            st.rerun()
    with r2_r:
        if st.button(
            "▶ Resume",
            type="primary" if em.is_paused else "secondary",
            use_container_width=True,
            disabled=not em.is_paused,
            key="cm_btn_resume",
        ):
            em.is_paused = False
            st.rerun()
    with r2_c:
        if st.button("Clear", use_container_width=True, key="cm_btn_clear"):
            em.clear_logs()
            st.rerun()
    with r2_t:
        abnormal_only = st.toggle("Abnormal Frames Only", value=False, key="cm_abn_toggle")

    state_txt = "Paused" if em.is_paused else ("Simulation Active" if em.transport.mode == "SIMULATION" else "Hardware Live")
    load_txt = f"{est_load_pct:.2f}% (Est.)" if frames else "N/A"
    with r2_s:
        st.markdown(
            f'<div style="background:#0E1B2F;border:1px solid #1E3658;border-radius:6px;'
            f'padding:6px 12px;text-align:right;font-family:monospace;font-size:0.75rem;color:#A7B5C8;">'
            f'Total Frames: <b style="color:#F2F6FC;">{len(frames):,}</b> &nbsp;&bull;&nbsp; '
            f'Bus Load: <b style="color:#31C8D2;">{load_txt}</b> &nbsp;&bull;&nbsp; '
            f'<span style="color:#22C58B;">{state_txt}</span></div>',
            unsafe_allow_html=True,
        )

    if not frames:
        with r2_e:
            st.button("Export CSV", disabled=True, use_container_width=True, key="cm_exp_empty")
        st.info(
            "No CAN frames captured yet. Click **Start Sim** in the sidebar (Simulation Mode) "
            "or connect your ESP32 on **04 — Hardware & Connection**."
        )
        return

    # --- Filter Frames (Newest First, Max 250 Rows) ---
    q = search_q.strip().lower()
    dir_target = "RX" if "RX)" not in dir_choice and "RX" in dir_choice else ("TX" if "TX" in dir_choice and "RX" not in dir_choice else "ALL")

    filtered_items: List[Tuple[CANFrame, Optional[float], Dict[str, str], bool, str]] = []
    table_rows: List[dict] = []

    for f, iat, info, abn, status_lbl in reversed(annotated):
        if selected_id_choice != "All IDs" and f.id_hex != selected_id_choice:
            continue
        if dir_target != "ALL" and f.direction != dir_target:
            continue
        if abnormal_only and not abn:
            continue

        desc = info["description"]
        if q:
            haystack = f"{f.id_hex} {f.payload_hex} {desc} {status_lbl}".lower()
            if q not in haystack:
                continue

        filtered_items.append((f, iat, info, abn, status_lbl))
        table_rows.append(
            {
                "Time": datetime.fromtimestamp(f.timestamp).strftime("%H:%M:%S.%f")[:-3],
                "CAN ID": f.id_hex,
                "Dir": f.direction,
                "DLC": f.dlc,
                "Payload (Hex)": f.payload_hex,
                "Freq (Hz)": f"{freqs_hz.get(f.arbitration_id, 0.0):.1f} Hz",
                "IAT (ms)": f"{iat:.1f} ms" if iat is not None else "—",
                "Counter": _extract_counter(f),
                "Parsed Signals": desc,
                "Status": status_lbl,
            }
        )
        if len(table_rows) >= 250:
            break

    # Populate Export CSV button with the real filtered rows
    with r2_e:
        if table_rows:
            st.download_button(
                "Export CSV",
                data=pd.DataFrame(table_rows).to_csv(index=False).encode("utf-8"),
                file_name=f"autocore_can_log_{datetime.now().strftime('%H%M%S')}.csv",
                mime="text/csv",
                use_container_width=True,
                key="cm_btn_export",
            )
        else:
            st.button("Export CSV", disabled=True, use_container_width=True, key="cm_btn_exp_dis")

    # =========================================================================
    # MAIN LIVE CAN TABLE (Clickable Row Selection + Abnormal Red Highlight)
    # =========================================================================
    selected_row_idx = 0
    if table_rows:
        df = pd.DataFrame(table_rows)

        def _row_style(row):
            if "ABNORMAL" in str(row["Status"]):
                return ["background-color: rgba(239, 83, 80, 0.24); color: #FCA5A5;"] * len(row)
            return [""] * len(row)

        styled = df.style.apply(_row_style, axis=1)
        table_event = st.dataframe(
            styled,
            use_container_width=True,
            hide_index=True,
            height=330,
            on_select="rerun",
            selection_mode="single-row",
            key="cm_live_table",
        )
        sel = getattr(table_event, "selection", None)
        if sel and getattr(sel, "rows", None):
            selected_row_idx = int(sel.rows[0])
    else:
        st.warning("No CAN frames match your current filter or search criteria.")

    # =========================================================================
    # BOTTOM TWO-COLUMN SPLIT: BYTE INSPECTOR (LEFT) | TRAFFIC RATE CHART (RIGHT)
    # =========================================================================
    col_insp, col_chart = st.columns([1.05, 1.0], gap="medium")

    with col_insp:
        if filtered_items:
            safe_idx = min(selected_row_idx, len(filtered_items) - 1)
            _render_byte_inspector_card(filtered_items[safe_idx][0])
        else:
            st.caption("Click any frame row above to inspect its raw bytes and decoded signals.")

    with col_chart:
        footer_src = "SIMULATION DATA" if em.transport.mode == "SIMULATION" else "LIVE HARDWARE DATA"
        st.markdown(
            f"""
            <div class="ac-card" style="padding-bottom:6px;margin-bottom:0;border-bottom-left-radius:0;border-bottom-right-radius:0;border-bottom:none;">
                <div class="ac-card-title" style="border-bottom:none;margin-bottom:0;padding-bottom:2px;">
                    <span>CAN Bus Frequency &amp; Traffic Rate (msg/s)</span>
                    <span style="background:#13243B;border:1px solid #31C8D2;color:#31C8D2;
                                 padding:2px 10px;border-radius:5px;font-family:monospace;font-size:0.78rem;">
                        {rate_msg_s:.1f} msg/s
                    </span>
                </div>
                <div style="font-size:0.74rem;color:#8592A6;font-family:monospace;">
                    Est. Host Bus Load: {load_txt} &nbsp;|&nbsp; {len(frames):,} Buffered Frames
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        fig = _build_traffic_rate_chart(frames)
        st.plotly_chart(fig, use_container_width=True, key="cm_rate_area_chart")
        st.markdown(
            f'<div style="text-align:right;font-size:0.68rem;font-family:monospace;color:#64748B;margin-top:-12px;">'
            f'{footer_src} &bull; Host-Observed &bull; 500 kbps CAN 2.0</div>',
            unsafe_allow_html=True,
        )