"""Page 3 — BMS and VCU Monitoring (Showcase-4 Layout) for AutoCore-CAN EV."""

from datetime import datetime
import time
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config.can_protocol import VCUState
from core.event_manager import EventManager
from core.ui_theme import apply_dark_plotly_layout, render_kpi_tile, render_kv_card
from database.repositories import AutoCoreRepository


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render Page 3: Separated BMS & VCU Monitoring with live Plotly charts."""
    st.markdown("### BMS & VCU Monitoring")

    mode = em.transport.mode
    bms = em.latest_bms
    vcu = em.latest_vcu
    bms_hist = list(em.bms_history)
    vcu_hist = list(em.vcu_history)

    # --- Communication Health Summary Strip ---
    vcu_sim = getattr(em.transport, "vcu_sim", None)
    accepted_cnt = (
        getattr(vcu_sim, "accepted_frame_count", len(vcu_hist))
        if vcu_sim is not None
        else len(vcu_hist)
    )
    rejected_cnt = getattr(vcu_sim, "rejected_frame_count", 0) if vcu_sim is not None else 0

    bms_age_txt = (
        f"{(time.time() - bms.timestamp) * 1000.0:.0f} ms"
        if bms is not None
        else "—"
    )
    vcu_age_txt = (
        f"{(time.time() - vcu.last_valid_rx_timestamp) * 1000.0:.0f} ms"
        if (vcu is not None and vcu.last_valid_rx_timestamp is not None)
        else "Never"
    )

    h1, h2, h3, h4 = st.columns(4)
    with h1:
        render_kpi_tile("Last BMS TX Age", bms_age_txt, f"Source: {mode}", tone="blue")
    with h2:
        render_kpi_tile("Last Valid VCU RX", vcu_age_txt, "CAN ID 0x180 -> STM32", tone="indigo")
    with h3:
        render_kpi_tile("Accepted Frames", str(accepted_cnt), "Validated by VCU", tone="green")
    with h4:
        render_kpi_tile(
            "Rejected Frames",
            str(rejected_cnt),
            f"Active DTCs: {len(em.dtc_manager.get_active_dtcs())}",
            tone="red" if rejected_cnt > 0 else "amber",
        )

    # --- Side-by-Side Telemetry Cards & Charts (Showcase-4 Panel 3) ---
    col_bms, col_vcu = st.columns(2, gap="medium")

    with col_bms:
        if bms is None:
            bms_rows = [("Telemetry", "Awaiting BMS frames (0x180)...", "#94A3B8")]
        else:
            bms_color = "#34D399" if bms.status.name == "NORMAL" else "#F87171"
            bms_rows = [
                ("Voltage (Generated)", f"{bms.voltage_v:.1f} V", "#38BDF8"),
                ("Current (Generated)", f"{bms.current_a:.1f} A", "#38BDF8"),
                ("State of Charge", f"{bms.soc_pct} %", "#34D399"),
                ("BMS Status", bms.status.name, bms_color),
                ("Rolling Counter", str(bms.rolling_counter), "#F1F5F9"),
            ]
        render_kv_card(
            title="BMS Monitoring (ESP32 — Generated)",
            rows=bms_rows,
            badge_text=f"{mode} | 0x180",
            badge_color="#38BDF8",
        )

        st.markdown("**Battery Voltage & SOC History (Generated vs. VCU Accepted)**")
        if bms_hist:
            fig_bat = go.Figure()
            fig_bat.add_trace(
                go.Scatter(
                    x=[_fmt_time(x.timestamp) for x in bms_hist[-80:]],
                    y=[x.voltage_v for x in bms_hist[-80:]],
                    mode="lines+markers",
                    name="BMS Voltage (V)",
                    line=dict(color="#10B981", width=2.2),
                    marker=dict(size=4),
                )
            )
            if vcu_hist:
                fig_bat.add_trace(
                    go.Scatter(
                        x=[_fmt_time(x.timestamp) for x in vcu_hist[-80:]],
                        y=[x.last_accepted_voltage_v for x in vcu_hist[-80:]],
                        mode="lines",
                        name="VCU Accepted Voltage (V)",
                        line=dict(color="#38BDF8", width=2.0, dash="dot"),
                    )
                )
            apply_dark_plotly_layout(fig_bat, height=230, y_title="Voltage (V)")
            st.plotly_chart(fig_bat, use_container_width=True, key="bms_voltage_trend")
        else:
            st.info("Start streaming or stepping to plot battery voltage history.")

    with col_vcu:
        if vcu is None:
            vcu_rows = [("Status", "Awaiting VCU frames (0x181)...", "#94A3B8")]
        else:
            st_color = (
                "#34D399"
                if vcu.state == VCUState.NORMAL
                else ("#FBBF24" if vcu.state == VCUState.WARNING else "#F87171")
            )
            vcu_rows = [
                ("VCU State", vcu.state.name, st_color),
                ("Simulated Torque Request", f"{vcu.simulated_torque_pct} %", "#FBBF24"),
                ("Last Accepted Voltage", f"{vcu.last_accepted_voltage_v:.1f} V", "#38BDF8"),
                ("Last Accepted BMS Counter", str(vcu.last_accepted_bms_counter), "#F1F5F9"),
                (
                    "Active Fault Flags",
                    f"0x{vcu.active_fault_flags:02X}",
                    "#F87171" if vcu.active_fault_flags else "#34D399",
                ),
                ("Active DTC Count", str(len(em.dtc_manager.get_active_dtcs())), "#F87171" if em.dtc_manager.get_active_dtcs() else "#34D399"),
            ]
        render_kv_card(
            title="VCU Monitoring (STM32 — Accepted)",
            rows=vcu_rows,
            badge_text=f"{mode} | 0x181",
            badge_color="#818CF8",
        )

        st.markdown("**VCU Operating State Timeline (0=INIT, 1=NORMAL, 2=WARN, 3=SAFE)**")
        if vcu_hist:
            recent_vcu = vcu_hist[-80:]
            state_colors = [
                "#34D399"
                if s.state == VCUState.NORMAL
                else ("#FBBF24" if s.state == VCUState.WARNING else "#EF4444")
                for s in recent_vcu
            ]
            fig_vcu = go.Figure()
            fig_vcu.add_trace(
                go.Scatter(
                    x=[_fmt_time(s.timestamp) for s in recent_vcu],
                    y=[int(s.state) for s in recent_vcu],
                    mode="lines+markers",
                    name="VCU State",
                    line=dict(color="#60A5FA", width=2.0, shape="hv"),
                    marker=dict(size=6, color=state_colors),
                )
            )
            fig_vcu.update_yaxes(
                tickvals=[0, 1, 2, 3],
                ticktext=["INIT", "NORMAL", "WARNING", "SAFE_STATE"],
                range=[-0.3, 3.4],
            )
            apply_dark_plotly_layout(fig_vcu, height=230, y_title="State")
            st.plotly_chart(fig_vcu, use_container_width=True, key="vcu_state_trend")
        else:
            st.info("Start streaming or stepping to plot VCU state transitions.")

    # --- VCU State Transition Log ---
    st.markdown("#### VCU State Transitions")
    if em.vcu_transitions:
        trans_rows = [
            {
                "Timestamp": datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3],
                "Previous State": prev_s,
                "New State": new_s,
                "Data Source": mode,
            }
            for ts, prev_s, new_s in reversed(em.vcu_transitions[-25:])
        ]
        st.dataframe(pd.DataFrame(trans_rows), use_container_width=True, hide_index=True, height=190)
    else:
        st.caption("No VCU state transitions recorded yet in this session.")