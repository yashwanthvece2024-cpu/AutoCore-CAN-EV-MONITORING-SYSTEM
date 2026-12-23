"""PAGE 03 — BMS & VCU Monitoring (Separated Data-Ownership View) for AutoCore-CAN EV."""

from datetime import datetime
import time
from typing import Optional, Tuple
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from communication.serial_transport import SerialTransport
from config.can_protocol import CAN_ID_BMS_STATUS, CAN_ID_VCU_STATUS, VCUState
from core.event_manager import EventManager
from core.ui_theme import apply_dark_plotly_layout, render_kpi_tile, render_kv_card
from database.repositories import AutoCoreRepository


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def _fmt_age_ms(ts: Optional[float]) -> str:
    if ts is None:
        return "Never"
    ms = max(0.0, (time.time() - ts) * 1000.0)
    return f"{ms:.0f} ms" if ms < 10_000 else f"{ms / 1000.0:.1f} s"


def _compute_id_rate_and_period(frames, target_id: int) -> Tuple[Optional[float], Optional[float]]:
    """Compute host-observed frequency (Hz) and mean period (ms) for a single CAN ID."""
    ts_list = [f.timestamp for f in frames if f.arbitration_id == target_id][-30:]
    if len(ts_list) < 2:
        return None, None
    diffs_ms = np.diff(ts_list) * 1000.0
    valid = diffs_ms[(diffs_ms > 0.0) & (diffs_ms < 5000.0)]
    if len(valid) == 0:
        return None, None
    mean_ms = float(np.mean(valid))
    hz = 1000.0 / mean_ms if mean_ms > 1e-6 else 0.0
    return round(hz, 1), round(mean_ms, 1)


def _make_semi_gauge(
    title: str,
    value: Optional[float],
    vmin: float,
    vmax: float,
    unit: str,
    bar_color: str,
) -> go.Figure:
    """Render a crisp dark-navy semi-circular telemetry gauge."""
    val = float(value) if value is not None else 0.0
    fig = go.Figure(
        go.Indicator(
            mode="gauge+number",
            value=val,
            number={
                "suffix": f" {unit}",
                "font": {
                    "size": 19,
                    "color": "#F2F6FC" if value is not None else "#8592A6",
                    "family": "monospace",
                },
            },
            title={"text": title, "font": {"size": 12, "color": "#A7B5C8"}},
            gauge={
                "shape": "angular",
                "axis": {
                    "range": [vmin, vmax],
                    "tickcolor": "#334155",
                    "tickfont": {"size": 9, "color": "#8592A6"},
                },
                "bar": {"color": bar_color if value is not None else "#334155", "thickness": 0.72},
                "bgcolor": "#07111F",
                "borderwidth": 1,
                "bordercolor": "#1E3658",
            },
        )
    )
    fig.update_layout(
        height=165,
        margin=dict(l=12, r=12, t=28, b=8),
        paper_bgcolor="rgba(14, 27, 47, 0.0)",
    )
    return fig


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render PAGE 03 — BMS & VCU Monitoring."""
    st.markdown(
        '<div style="font-size:0.74rem;color:#8592A6;margin-bottom:2px;">'
        'ECU-in-the-Loop Validation Workstation / <span style="color:#A7B5C8;">BMS &amp; VCU Monitoring</span></div>'
        '<div style="font-size:1.35rem;font-weight:700;color:#F2F6FC;margin-bottom:8px;">03. BMS &amp; VCU Monitoring</div>',
        unsafe_allow_html=True,
    )

    with st.expander("ℹ What is BMS & VCU Monitoring & why is it important?", expanded=False):
        st.markdown(
            "- **Purpose:** Separates **ESP32 BMS Generated Telemetry (`0x180`)** from **STM32 VCU Independently Accepted State (`0x181`)**.\n"
            "- **Why it matters:** During a voltage or SOC fault, the BMS transmits corrupted values—this page proves the VCU rejected the bad frame, kept its last safe voltage, raised the fault flag, and dropped torque to `0%`.\n"
            "- **Protocol Honesty:** Accepted Current and Accepted SOC are not carried in the locked `0x181` frame and are therefore never copied from the BMS side."
        )

    mode = em.transport.mode
    is_hw = isinstance(em.transport, SerialTransport)
    connected = em.transport.is_connected()
    bms = em.latest_bms
    vcu = em.latest_vcu
    bms_hist = list(em.bms_history)
    vcu_hist = list(em.vcu_history)
    frames = list(em.can_frames)

    bms_hz, bms_period_ms = _compute_id_rate_and_period(frames, CAN_ID_BMS_STATUS)
    vcu_hz, _ = _compute_id_rate_and_period(frames, CAN_ID_VCU_STATUS)

    # Distinguish simulator acceptance, ESP32 summary counters and raw host frames.
    vcu_sim = getattr(em.transport, "vcu_sim", None)
    if not is_hw and vcu_sim is not None:
        acc_val = f"{getattr(vcu_sim, 'accepted_frame_count', 0):,}"
        acc_title = "VCU Accepted Frames"
        acc_sub = "Validated 0x180 (Simulated VCU)"
        rej_cnt = int(getattr(vcu_sim, "rejected_frame_count", 0))
        rej_val = f"{rej_cnt:,}"
        rej_sub = "Rejected / Out-of-Spec (Simulated)"
        rej_tone = "red" if rej_cnt > 0 else "amber"
    elif is_hw and getattr(em.transport, "telemetry_schema_seen", False):
        summary_vcu_rx = int(getattr(em.transport, "can_rx_count", 0) or 0)
        acc_val = f"{summary_vcu_rx:,}"
        acc_title = "VCU Responses Received"
        acc_sub = "ESP32-reported valid 0x181 RX count (summary)"
        rej_val = "N/A"
        rej_sub = "Rejected-frame count not reported by current firmware"
        rej_tone = "grey"
    else:
        hw_vcu_rx = sum(1 for f in frames if f.arbitration_id == CAN_ID_VCU_STATUS)
        acc_val = f"{hw_vcu_rx:,}" if connected else "N/A"
        acc_title = "VCU Frames Observed"
        acc_sub = "Raw 0x181 RX frames captured by host"
        rej_val = "N/A"
        rej_sub = "Not reported in 0x181 (Needs HW)"
        rej_tone = "grey"

    # =========================================================================
    # TOP 4 COMMUNICATION HEALTH KPI TILES
    # =========================================================================
    bms_age = _fmt_age_ms(bms.timestamp) if bms is not None else "Never"
    vcu_age = _fmt_age_ms(vcu.last_valid_rx_timestamp) if vcu is not None else "Never"
    bms_rate_str = f"{bms_hz:.1f} Hz ({bms_period_ms:.0f} ms)" if (bms_hz and bms_period_ms) else "Nominal 100 ms"
    if is_hw and getattr(em.transport, "telemetry_schema_seen", False):
        vcu_rate_str = "Response timing from ESP32 summary" if vcu is not None and vcu.last_valid_rx_timestamp else "Awaiting ESP32-reported 0x181 response"
    else:
        vcu_rate_str = f"ID 0x181 @ {vcu_hz:.1f} Hz" if vcu_hz else "ID 0x181 (Awaiting RX)"

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_tile(
            "Last BMS TX Age",
            bms_age,
            f"0x180 • {bms_rate_str}",
            tone="green" if (connected and bms is not None and em.active_fault_mode != "TIMEOUT") else "grey",
        )
    with k2:
        render_kpi_tile(
            "Last Valid VCU RX",
            vcu_age,
            vcu_rate_str,
            tone="blue" if (connected and vcu is not None) else "grey",
        )
    with k3:
        render_kpi_tile(
            acc_title,
            acc_val,
            acc_sub,
            tone="indigo" if connected else "grey",
        )
    with k4:
        render_kpi_tile(
            "VCU Rejected Frames",
            rej_val,
            rej_sub,
            tone=rej_tone,
        )

    if is_hw and getattr(em.transport, "telemetry_schema_seen", False) and not frames:
        st.info(
            "The current ESP32 firmware sends aggregate JSON telemetry (including TX-success, "
            "VCU RX count and the latest VCU state), not individual raw CAN frame records. "
            "Therefore host-captured frame tables and frequency charts can remain empty even "
            "while the ESP32 summary reports a healthy BMS↔VCU link."
        )

    # =========================================================================
    # TWO SEPARATED TELEMETRY COLUMNS: BMS (0x180) vs VCU (0x181)
    # =========================================================================
    col_bms, col_vcu = st.columns(2, gap="medium")
    src_badge = "SIMULATION DATA" if mode == "SIMULATION" else "LIVE HARDWARE DATA"

    # --- LEFT COLUMN: BMS GENERATED TELEMETRY (ESP32 — CAN 0x180) ---
    with col_bms:
        st.markdown(
            f'<div class="ac-card" style="padding-bottom:8px;">'
            f'<div class="ac-card-title" style="margin-bottom:4px;">'
            f'<span>BMS Generated Telemetry (ESP32 &mdash; CAN 0x180)</span>'
            f'<span style="font-size:0.70rem;font-family:monospace;padding:2px 8px;border-radius:4px;'
            f'border:1px solid #31C8D2;color:#31C8D2;">{mode} | TX</span></div>',
            unsafe_allow_html=True,
        )

        g1, g2, g3 = st.columns(3)
        with g1:
            st.plotly_chart(
                _make_semi_gauge("Voltage", bms.voltage_v if bms else None, 0, 480, "V", "#31C8D2"),
                use_container_width=True,
                key="bms_vcu_g_v",
            )
        with g2:
            st.plotly_chart(
                _make_semi_gauge("Current", bms.current_a if bms else None, -100, 150, "A", "#2563EB"),
                use_container_width=True,
                key="bms_vcu_g_i",
            )
        with g3:
            st.plotly_chart(
                _make_semi_gauge("State of Charge", float(bms.soc_pct) if bms else None, 0, 100, "%", "#22C58B"),
                use_container_width=True,
                key="bms_vcu_g_soc",
            )

        bms_meta_rows = [
            (
                "BMS Status (Byte 5)",
                bms.status.name if bms else "Awaiting 0x180",
                "#22C58B" if (bms and bms.status.name == "NORMAL") else ("#EF5350" if bms else "#8592A6"),
            ),
            ("Rolling Counter (Byte 6)", str(bms.rolling_counter) if bms else "—", "#F2F6FC"),
            ("Observed TX Rate / Period", bms_rate_str, "#31C8D2"),
            ("Last TX Timestamp", _fmt_time(bms.timestamp) if bms else "Never", "#A7B5C8"),
        ]
        render_kv_card("ESP32 Generated Signal Status", bms_meta_rows, badge_text=src_badge, badge_color="#31C8D2")

        st.markdown(
            f'<div class="ac-card-title" style="margin-top:6px;">'
            f'<span>BMS Generated Voltage vs VCU Accepted Voltage</span>'
            f'<span style="font-size:0.68rem;font-family:monospace;color:#8592A6;">{src_badge}</span></div>',
            unsafe_allow_html=True,
        )
        if bms_hist or vcu_hist:
            fig_cmp = go.Figure()
            if bms_hist:
                fig_cmp.add_trace(
                    go.Scatter(
                        x=[_fmt_time(x.timestamp) for x in bms_hist[-80:]],
                        y=[x.voltage_v for x in bms_hist[-80:]],
                        mode="lines",
                        name="BMS Generated (0x180)",
                        line=dict(color="#22C58B", width=2.2),
                        fill="tozeroy",
                        fillcolor="rgba(34, 197, 139, 0.08)",
                    )
                )
            if vcu_hist:
                fig_cmp.add_trace(
                    go.Scatter(
                        x=[_fmt_time(x.timestamp) for x in vcu_hist[-80:]],
                        y=[x.last_accepted_voltage_v for x in vcu_hist[-80:]],
                        mode="lines",
                        name="VCU Accepted (0x181)",
                        line=dict(color="#31C8D2", width=2.0, dash="dot"),
                    )
                )
            apply_dark_plotly_layout(fig_cmp, height=225, y_title="Voltage (V)")
            st.plotly_chart(fig_cmp, use_container_width=True, key="bms_vcu_volt_cmp")
        else:
            st.info("Start Simulation or connect Hardware to compare BMS-generated vs. VCU-accepted voltage.")

        st.markdown("</div>", unsafe_allow_html=True)

    # --- RIGHT COLUMN: VCU INDEPENDENTLY ACCEPTED STATE (STM32 — CAN 0x181) ---
    with col_vcu:
        if vcu is None:
            vcu_rows = [
                ("VCU State (Byte 0)", "NOT RESPONDING", "#8592A6"),
                ("Accepted Voltage (Bytes 2–3)", "Awaiting 0x181", "#8592A6"),
                ("Simulated Torque (Byte 4)", "—", "#8592A6"),
                ("Accepted BMS Counter (Byte 5)", "—", "#8592A6"),
                ("VCU Rolling Counter (Byte 6)", "—", "#8592A6"),
                ("Active Fault Flags (Byte 1)", "—", "#8592A6"),
                ("Validation Status", "UNVERIFIED", "#8592A6"),
            ]
            vcu_badge = "NO RX"
            vcu_badge_col = "#8592A6"
        else:
            st_col = (
                "#22C58B"
                if vcu.state == VCUState.NORMAL
                else ("#F4B740" if vcu.state == VCUState.WARNING else "#EF5350")
            )
            val_ok = vcu.state == VCUState.NORMAL and vcu.active_fault_flags == 0
            vcu_rows = [
                ("VCU State (Byte 0)", vcu.state.name, st_col),
                ("Accepted Voltage (Bytes 2–3)", f"{vcu.last_accepted_voltage_v:.1f} V", "#31C8D2"),
                ("Simulated Torque (Byte 4)", f"{vcu.simulated_torque_pct} %", "#F4B740"),
                ("Accepted BMS Counter (Byte 5)", str(vcu.last_accepted_bms_counter), "#F2F6FC"),
                ("VCU Rolling Counter (Byte 6)", str(vcu.vcu_rolling_counter), "#A7B5C8"),
                (
                    "Active Fault Flags (Byte 1)",
                    f"0x{vcu.active_fault_flags:02X}" + (" (None)" if vcu.active_fault_flags == 0 else " (FAULT)"),
                    "#22C58B" if vcu.active_fault_flags == 0 else "#EF5350",
                ),
                (
                    "Validation Status",
                    "PASS — NOMINAL" if val_ok else "FAULT DETECTED",
                    "#22C58B" if val_ok else "#EF5350",
                ),
            ]
            vcu_badge = vcu.state.name
            vcu_badge_col = st_col

        render_kv_card(
            title="VCU Independently Accepted State (STM32 — CAN 0x181)",
            rows=vcu_rows,
            badge_text=f"{mode} | {vcu_badge}",
            badge_color=vcu_badge_col,
        )

        # Permanent Protocol-Gap Notice (Never copy BMS Current or SOC into VCU panel)
        st.markdown(
            """
            <div class="ac-gap-box" style="margin-bottom:12px;">
                <b>&#9432; Accepted Current &amp; SOC: NOT IN 0x181 (Protocol Gap DEC-001)</b><br/>
                Current and SOC are not carried in the locked <code>0x181</code> VCU payload specification.
                BMS-generated values are never copied into this VCU panel.
            </div>
            """,
            unsafe_allow_html=True,
        )

        st.markdown(
            f'<div class="ac-card-title" style="margin-top:4px;">'
            f'<span>VCU Operating State Timeline (INIT / NORMAL / WARNING / SAFE_STATE)</span>'
            f'<span style="font-size:0.68rem;font-family:monospace;color:#8592A6;">{src_badge}</span></div>',
            unsafe_allow_html=True,
        )
        if vcu_hist:
            recent_vcu = vcu_hist[-80:]
            marker_cols = [
                "#22C58B"
                if s.state == VCUState.NORMAL
                else ("#F4B740" if s.state == VCUState.WARNING else ("#EF5350" if s.state == VCUState.SIMULATED_SAFE_STATE else "#8592A6"))
                for s in recent_vcu
            ]
            fig_tl = go.Figure()
            fig_tl.add_trace(
                go.Scatter(
                    x=[_fmt_time(s.timestamp) for s in recent_vcu],
                    y=[int(s.state) for s in recent_vcu],
                    mode="lines+markers",
                    name="VCU State",
                    line=dict(color="#31C8D2", width=2.2, shape="hv"),
                    marker=dict(size=6, color=marker_cols),
                    fill="tozeroy",
                    fillcolor="rgba(49, 200, 210, 0.08)",
                )
            )
            fig_tl.update_yaxes(
                tickvals=[0, 1, 2, 3],
                ticktext=["INIT (0)", "NORMAL (1)", "WARNING (2)", "SAFE_STATE (3)"],
                range=[-0.3, 3.4],
            )
            apply_dark_plotly_layout(fig_tl, height=225, y_title="")
            fig_tl.update_layout(showlegend=False)
            st.plotly_chart(fig_tl, use_container_width=True, key="bms_vcu_state_tl")
        else:
            st.info("Start Simulation or connect Hardware to observe the VCU operating state timeline.")

    # =========================================================================
    # COLLAPSIBLE VCU STATE TRANSITION AUDIT LOG
    # =========================================================================
    with st.expander(f"VCU State Transition History ({len(em.vcu_transitions)} recorded)", expanded=False):
        if em.vcu_transitions:
            t_rows = [
                {
                    "Timestamp": datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3],
                    "Previous State": prev_s,
                    "New State": new_s,
                    "Data Source": mode,
                }
                for ts, prev_s, new_s in reversed(em.vcu_transitions[-30:])
            ]
            st.dataframe(pd.DataFrame(t_rows), use_container_width=True, hide_index=True, height=200)
        else:
            st.caption("No VCU state transitions recorded yet in this session.")