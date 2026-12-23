"""PAGE 07 — Diagnostic Console (Project-Defined UDS Subset) for AutoCore-CAN EV."""

from datetime import datetime
import json
from typing import List
import pandas as pd
import streamlit as st

from communication.serial_transport import SerialTransport
from core.event_manager import EventManager
from core.ui_theme import render_kpi_tile, render_kv_card
from database.repositories import AutoCoreRepository
from diagnostics.isotp import encode_single_frame
from diagnostics.uds_client import (
    CAN_ID_DIAG_REQ,
    CAN_ID_DIAG_RESP,
    PROJECT_DIDS,
    SESSION_SUBFUNCTIONS,
    UDSClient,
    UDSExchangeRecord,
)


def _fmt_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3]


def _render_frame_hex_strip(label: str, can_id_hex: str, hex_str: str, accent: str) -> None:
    """Render a compact dark-navy hex byte strip for TX 0x700 or RX 0x708."""
    parts = hex_str.split() if hex_str and hex_str not in ("—", "AWAITING 0x708") else []
    if parts:
        badges = "".join(
            f'<span style="display:inline-block;background:#13243B;border:1px solid {accent if i == 0 else "#2A4365"};'
            f'border-radius:4px;padding:3px 7px;margin-right:4px;font-family:monospace;font-size:0.78rem;'
            f'font-weight:700;color:{"#31C8D2" if i == 0 else "#F2F6FC"};">{b}</span>'
            for i, b in enumerate(parts)
        )
    else:
        badges = f'<span style="font-family:monospace;font-size:0.80rem;color:#8592A6;">{hex_str}</span>'

    st.markdown(
        f"""
        <div style="background:#0B1628;border:1px solid #1E3658;border-left:3px solid {accent};
                    border-radius:7px;padding:9px 12px;margin:6px 0 10px 0;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                <span style="font-size:0.72rem;font-weight:700;color:#A7B5C8;text-transform:uppercase;letter-spacing:0.5px;">{label}</span>
                <span style="font-family:monospace;font-size:0.74rem;color:{accent};font-weight:700;">{can_id_hex} &middot; DLC 8</span>
            </div>
            <div>{badges}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render PAGE 07 — Diagnostic Console (0x700 / 0x708 Project-Defined UDS Subset)."""
    st.markdown(
        '<div style="font-size:0.74rem;color:#8592A6;margin-bottom:2px;">'
        'ECU-in-the-Loop Validation Workstation / <span style="color:#A7B5C8;">Diagnostic Console</span></div>'
        '<div style="font-size:1.35rem;font-weight:700;color:#F2F6FC;margin-bottom:8px;">07. Diagnostic Console</div>',
        unsafe_allow_html=True,
    )

    with st.expander("ℹ What is Diagnostic Console & why is it important?", expanded=False):
        st.markdown(
            "- **Purpose:** Sends on-demand diagnostic requests (`CAN 0x700`) and inspects responses (`CAN 0x708`) using Single-Frame ISO-TP for services **`0x10`**, **`0x22`**, and **`0x19`**.\n"
            "- **Why it matters:** Validates that the VCU can switch diagnostic sessions, report live internal DIDs (`0xF101`–`0xF103`), return active DTCs, and cleanly reject unsupported queries with Negative Response Codes (`0x7F` NRC `0x12`/`0x31`).\n"
            "- **How to use:** Choose a service and subfunction/DID (or use a Quick Preset), inspect the exact 8-byte ISO-TP preview, click **Send Diagnostic Request**, and inspect the decoded response and history log."
        )

    mode = em.transport.mode
    is_hw = isinstance(em.transport, SerialTransport)
    connected = em.transport.is_connected()

    # Mandatory honest scope banner
    st.markdown(
        f"""
        <div style="background:rgba(49,200,210,0.09);border:1px solid #31C8D2;border-left:4px solid #31C8D2;
                    border-radius:7px;padding:8px 14px;margin-bottom:12px;font-size:0.79rem;color:#CBD5E1;">
            <b>PROJECT-DEFINED UDS SUBSET &mdash; NOT FULL ISO 14229 / OEM UDS COMPLIANCE.</b>
            Transport: Single-Frame ISO-TP (1&ndash;7 payload bytes) on <code>0x{CAN_ID_DIAG_REQ:03X}</code> (Req) /
            <code>0x{CAN_ID_DIAG_RESP:03X}</code> (Resp). Supported services: <code>0x10</code>, <code>0x22</code>, <code>0x19</code>.
            Active Source: <b style="color:#F4B740;">{mode}</b>.
        </div>
        """,
        unsafe_allow_html=True,
    )

    if "uds_history" not in st.session_state:
        st.session_state.uds_history = []
    if "uds_active_session" not in st.session_state:
        st.session_state.uds_active_session = 0x01

    client = UDSClient(em)
    client.active_session = st.session_state.uds_active_session
    history: List[UDSExchangeRecord] = st.session_state.uds_history

    # =========================================================================
    # TOP 4 KPI STATUS TILES
    # =========================================================================
    pos_cnt = sum(1 for r in history if r.positive)
    neg_cnt = len(history) - pos_cnt
    rtts = [r.rtt_ms for r in history if r.rtt_ms is not None]
    avg_rtt = f"{(sum(rtts) / len(rtts)):.2f} ms" if rtts else "N/A"
    sess_name = SESSION_SUBFUNCTIONS.get(st.session_state.uds_active_session, f"0x{st.session_state.uds_active_session:02X}")

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_tile(
            "Active Session",
            f"0x{st.session_state.uds_active_session:02X}",
            sess_name,
            tone="cyan" if connected else "grey",
        )
    with k2:
        render_kpi_tile(
            "Diagnostic Requests",
            str(len(history)),
            f"OK: {pos_cnt} | Neg/Err: {neg_cnt}",
            tone="blue",
        )
    with k3:
        render_kpi_tile(
            "Avg Round-Trip (Host)",
            avg_rtt,
            "Monotonic host clock",
            tone="indigo" if rtts else "grey",
        )
    with k4:
        render_kpi_tile(
            "Transport Status",
            "READY" if connected else "DISCONNECTED",
            f"0x{CAN_ID_DIAG_REQ:03X} -> 0x{CAN_ID_DIAG_RESP:03X} ({mode})",
            tone="green" if (connected and is_hw) else ("amber" if connected else "red"),
        )

    # =========================================================================
    # MAIN TWO-COLUMN SPLIT: REQUEST BUILDER (LEFT) | RESPONSE INSPECTOR (RIGHT)
    # =========================================================================
    col_left, col_right = st.columns([1.02, 1.12], gap="medium")

    with col_left:
        st.markdown("#### UDS Request Builder")

        service_map = {
            "0x10 — Diagnostic Session Control": 0x10,
            "0x22 — Read Data By Identifier": 0x22,
            "0x19 — Read DTC Information": 0x19,
        }
        svc_choice = st.selectbox(
            "Diagnostic Service (SID)",
            options=list(service_map.keys()),
            key="diag_svc_sel",
        )
        sid = service_map[svc_choice]

        if sid == 0x10:
            sub_opts = {f"0x{k:02X} — {v}": k for k, v in SESSION_SUBFUNCTIONS.items()}
            sub_opts["0x99 — Unsupported Subfunction (Verify NRC 0x12)"] = 0x99
            param = sub_opts[st.selectbox("Session Subfunction", options=list(sub_opts.keys()), key="diag_sub_10")]
        elif sid == 0x22:
            did_opts = {f"0x{k:04X} — {v}": k for k, v in PROJECT_DIDS.items()}
            did_opts["0xF199 — Unsupported DID (Verify NRC 0x31)"] = 0xF199
            param = did_opts[st.selectbox("Project Data Identifier (DID)", options=list(did_opts.keys()), key="diag_did_22")]
        else:
            dtc_opts = {
                "0x02 — Report DTC By Status Mask": 0x02,
                "0x99 — Unsupported Subfunction (Verify NRC 0x12)": 0x99,
            }
            param = dtc_opts[st.selectbox("Subfunction", options=list(dtc_opts.keys()), key="diag_sub_19")]

        timeout_ms = st.number_input(
            "Response Timeout (ms)",
            min_value=100,
            max_value=5000,
            value=1000,
            step=100,
            key="diag_timeout_ms",
        )

        # Live ISO-TP Single Frame preview
        uds_payload = client.build_request_payload(sid, param)
        preview_bytes = encode_single_frame(uds_payload)
        preview_hex = " ".join(f"{b:02X}" for b in preview_bytes)
        _render_frame_hex_strip(
            label="ISO-TP Single-Frame TX Preview (Byte 0 = PCI Length)",
            can_id_hex=f"CAN TX 0x{CAN_ID_DIAG_REQ:03X}",
            hex_str=preview_hex,
            accent="#2563EB",
        )

        b_send, b_clear = st.columns([1.4, 0.85], gap="small")
        with b_send:
            if st.button(
                "▶ Send Diagnostic Request",
                type="primary",
                use_container_width=True,
                disabled=not connected,
                key="diag_btn_send",
            ):
                rec = client.send_request(sid, param, timeout_ms=int(timeout_ms))
                st.session_state.uds_active_session = client.active_session
                st.session_state.uds_history.insert(0, rec)
                st.rerun()
        with b_clear:
            if st.button("Clear History", use_container_width=True, key="diag_btn_clear"):
                st.session_state.uds_history = []
                st.rerun()

        # Quick one-click diagnostic presets for fast testing
        st.markdown(
            '<div style="font-size:0.74rem;color:#8592A6;margin-top:8px;margin-bottom:4px;font-weight:600;">'
            'QUICK DIAGNOSTIC PRESETS</div>',
            unsafe_allow_html=True,
        )
        p1, p2, p3 = st.columns(3, gap="small")
        with p1:
            if st.button("Ext Session (0x10)", use_container_width=True, disabled=not connected, key="diag_pre_10"):
                rec = client.send_request(0x10, 0x03, timeout_ms=int(timeout_ms))
                st.session_state.uds_active_session = client.active_session
                st.session_state.uds_history.insert(0, rec)
                st.rerun()
        with p2:
            if st.button("Read Voltage (0x22)", use_container_width=True, disabled=not connected, key="diag_pre_22"):
                rec = client.send_request(0x22, 0xF102, timeout_ms=int(timeout_ms))
                st.session_state.uds_history.insert(0, rec)
                st.rerun()
        with p3:
            if st.button("Read DTCs (0x19)", use_container_width=True, disabled=not connected, key="diag_pre_19"):
                rec = client.send_request(0x19, 0x02, timeout_ms=int(timeout_ms))
                st.session_state.uds_history.insert(0, rec)
                st.rerun()

        if not connected:
            st.warning("Connect Simulation (Sidebar) or Physical Hardware (**Page 04**) to transmit UDS requests.")

    with col_right:
        st.markdown("#### Response & Decoded Output")
        if not history:
            st.info(
                "No diagnostic exchanges recorded yet. Select a service on the left (or click a Quick Preset) "
                "and press **▶ Send Diagnostic Request**."
            )
        else:
            sel_idx = st.session_state.get("diag_selected_idx", 0)
            safe_idx = min(sel_idx, len(history) - 1)
            inspected = history[safe_idx]

            accent_col = "#22C58B" if inspected.positive else "#EF5350"
            _render_frame_hex_strip(
                label=f"ISO-TP Response Payload ({'POSITIVE' if inspected.positive else 'NEGATIVE / PENDING'})",
                can_id_hex=f"CAN RX {inspected.resp_id_hex}",
                hex_str=inspected.resp_hex,
                accent=accent_col,
            )

            rows = [
                ("Service Requested", inspected.service_name, "#31C8D2"),
                ("Response Classification", inspected.status_label, accent_col),
                ("Decoded Output", inspected.decoded_summary, "#F2F6FC"),
                ("Request Payload (0x700)", inspected.req_hex, "#A7B5C8"),
                (
                    "Round-Trip Time (Host)",
                    f"{inspected.rtt_ms:.3f} ms" if inspected.rtt_ms is not None else "N/A",
                    "#31C8D2",
                ),
                ("Timestamp", _fmt_ts(inspected.timestamp), "#A7B5C8"),
                (
                    "Data Source",
                    f"{inspected.data_source} (Simulated Responder)" if inspected.data_source == "SIMULATION" else inspected.data_source,
                    "#F4B740" if inspected.data_source == "SIMULATION" else "#31C8D2",
                ),
            ]
            for k, v in inspected.parsed_fields.items():
                rows.append((k, v, "#CBD5E1"))

            render_kv_card(
                title="Diagnostic Response Inspector",
                rows=rows,
                badge_text=inspected.status_label,
                badge_color=accent_col,
            )

    # =========================================================================
    # DIAGNOSTIC EXCHANGE HISTORY TABLE (Clickable Row Selection + Exports)
    # =========================================================================
    st.markdown("#### Diagnostic Exchange History")
    if history:
        df = pd.DataFrame(
            [
                {
                    "Time": _fmt_ts(r.timestamp),
                    "Service": r.service_name,
                    "Req ID": r.req_id_hex,
                    "Req Payload": r.req_hex,
                    "Resp ID": r.resp_id_hex,
                    "Resp Payload": r.resp_hex,
                    "Status": r.status_label,
                    "RTT (ms)": f"{r.rtt_ms:.3f}" if r.rtt_ms is not None else "—",
                    "Source": r.data_source,
                    "Decoded Result": r.decoded_summary,
                }
                for r in history
            ]
        )

        def _style_uds_row(row):
            if str(row["Status"]).startswith("OK"):
                return ["background-color: rgba(34, 197, 139, 0.10); color: #A7F3D0;"] * len(row)
            return ["background-color: rgba(239, 83, 80, 0.18); color: #FCA5A5;"] * len(row)

        ev = st.dataframe(
            df.style.apply(_style_uds_row, axis=1),
            use_container_width=True,
            hide_index=True,
            height=240,
            on_select="rerun",
            selection_mode="single-row",
            key="diag_hist_table",
        )
        sel = getattr(ev, "selection", None)
        if sel and getattr(sel, "rows", None):
            new_idx = int(sel.rows[0])
            if new_idx != st.session_state.get("diag_selected_idx", 0):
                st.session_state.diag_selected_idx = new_idx
                st.rerun()

        e1, e2, _ = st.columns([1.0, 1.0, 2.5], gap="small")
        with e1:
            st.download_button(
                "⬇ Export History (CSV)",
                data=df.to_csv(index=False).encode("utf-8"),
                file_name=f"autocore_uds_log_{datetime.now().strftime('%H%M%S')}.csv",
                mime="text/csv",
                use_container_width=True,
                key="diag_exp_csv",
            )
        with e2:
            json_records = [
                {
                    "timestamp": r.timestamp,
                    "service": r.service_name,
                    "req_id": r.req_id_hex,
                    "req_hex": r.req_hex,
                    "resp_id": r.resp_id_hex,
                    "resp_hex": r.resp_hex,
                    "positive": r.positive,
                    "status": r.status_label,
                    "rtt_ms": r.rtt_ms,
                    "data_source": r.data_source,
                    "decoded_summary": r.decoded_summary,
                    "parsed_fields": r.parsed_fields,
                }
                for r in history
            ]
            st.download_button(
                "⬇ Export History (JSON)",
                data=json.dumps(json_records, indent=2).encode("utf-8"),
                file_name=f"autocore_uds_log_{datetime.now().strftime('%H%M%S')}.json",
                mime="application/json",
                use_container_width=True,
                key="diag_exp_json",
            )
    else:
        st.caption("Diagnostic exchange history is empty.")