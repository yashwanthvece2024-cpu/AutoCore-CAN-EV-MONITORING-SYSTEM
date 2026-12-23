"""PAGE 01 — System Overview (ECU Validation Command Centre) for AutoCore-CAN EV."""

from collections import defaultdict
from datetime import datetime
import time
from typing import Dict, List
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from communication.mock_transport import MockTransport
from communication.serial_transport import (
    SerialTransport,
    discover_serial_ports,
    select_preferred_serial_port,
)
from config.can_protocol import CAN_ID_BMS_STATUS, CAN_ID_VCU_STATUS, VCUState
from config.settings import MODE_SIMULATION
from core.event_manager import EventManager
from core.ui_theme import apply_dark_plotly_layout, render_kpi_tile, render_kv_card
from core.validation import ECUValidationEngine
from database.repositories import AutoCoreRepository


def _fmt_ts(ts: float | None) -> str:
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3]


def _fmt_age(ts: float | None) -> str:
    if ts is None:
        return "Never"
    ms = max(0.0, (time.time() - ts) * 1000.0)
    return f"{ms:.0f} ms ago" if ms < 10_000 else f"{ms / 1000.0:.1f} s ago"


def _make_gauge(title: str, value: float | None, vmin: float, vmax: float, unit: str, color: str) -> go.Figure:
    val = float(value) if value is not None else 0.0
    fig = go.Figure(
        go.Indicator(
            mode="gauge+number",
            value=val,
            number={
                "suffix": f" {unit}",
                "font": {"size": 20, "color": "#F2F6FC" if value is not None else "#8592A6", "family": "monospace"},
            },
            title={"text": title, "font": {"size": 12, "color": "#A7B5C8"}},
            gauge={
                "axis": {"range": [vmin, vmax], "tickcolor": "#475569", "tickfont": {"size": 9, "color": "#8592A6"}},
                "bar": {"color": color if value is not None else "#334155", "thickness": 0.72},
                "bgcolor": "#07111F",
                "borderwidth": 1,
                "bordercolor": "#1E3658",
            },
        )
    )
    fig.update_layout(
        height=165,
        margin=dict(l=14, r=14, t=30, b=8),
        paper_bgcolor="rgba(14,27,47,0.0)",
    )
    return fig


def _render_topology_and_states(em: EventManager, ports: list) -> None:
    """Section B: Visual System Topology + Individual Device States Table."""
    is_hw = isinstance(em.transport, SerialTransport)
    connected = em.transport.is_connected()

    if not is_hw:
        mode_tag = "SIMULATED TOPOLOGY — SYNTHETIC DATA"
        tag_col = "#F4B740"
        c_usb = "#F4B740" if connected else "#8592A6"
        c_esp = "#F4B740" if connected else "#8592A6"
        c_can = "#F4B740" if connected else "#8592A6"
        c_stm = "#F4B740" if (connected and em.latest_vcu) else "#8592A6"
        usb_lbl = "SIMULATED" if connected else "IDLE"
        can_lbl = "500 kbps (SIM)" if connected else "OFFLINE"

        device_states = [
            ("Laptop application", "Running", "#22C58B"),
            ("ESP32 (BMS Emulator)", "Simulated" if connected else "Idle (Sim)", "#F4B740" if connected else "#8592A6"),
            ("USB connection", f"{len(ports)} physical port(s)" if ports else "Available (no device)", "#31C8D2" if ports else "#8592A6"),
            ("Wi-Fi connection", "Unavailable (No Wi-Fi FW)", "#8592A6"),
            ("CAN link", "Active (Simulated 500k)" if connected else "No activity", "#F4B740" if connected else "#8592A6"),
            ("STM32 VCU", f"Simulated ({em.latest_vcu.state.name})" if (connected and em.latest_vcu) else "Not responding", "#F4B740" if (connected and em.latest_vcu) else "#8592A6"),
            ("Complete system", "Simulation" if connected else "Simulation (Idle)", "#F4B740"),
        ]
    else:
        esp_ver = em.transport.esp32_firmware_id is not None
        can_init = em.transport.can_initialized
        stm_resp = em.transport.stm32_responding
        e2e = em.transport.is_end_to_end_verified()

        mode_tag = "CAN PATH VERIFIED (ESP32 SUMMARY)" if e2e else ("LIVE HARDWARE — PARTIAL CONNECTION" if connected else "HARDWARE DISCONNECTED")
        tag_col = "#22C58B" if e2e else ("#F4B740" if connected else "#EF5350")
        c_usb = "#22C58B" if connected else "#EF5350"
        c_esp = "#22C58B" if esp_ver else ("#F4B740" if connected else "#EF5350")
        c_can = "#22C58B" if can_init else "#8592A6"
        c_stm = "#22C58B" if stm_resp else "#8592A6"
        usb_lbl = f"USB {em.transport.port}" if connected else "DISCONNECTED"
        can_lbl = "500 kbps CAN" if can_init else "NO ACTIVITY"

        device_states = [
            ("Laptop application", "Running", "#22C58B"),
            ("ESP32 (BMS Emulator)", "Verified" if esp_ver else ("Detected (Serial Open)" if connected else "Disconnected"), "#22C58B" if esp_ver else ("#F4B740" if connected else "#EF5350")),
            ("USB connection", f"Active ({em.transport.port})" if connected else ("Available" if ports else "Disconnected"), "#22C58B" if connected else "#EF5350"),
            ("Wi-Fi connection", "Unavailable (No Wi-Fi FW)", "#8592A6"),
            ("CAN link", "Active" if can_init else ("No activity" if connected else "Unavailable"), "#22C58B" if can_init else "#8592A6"),
            ("STM32 VCU", "Verified (0x181)" if e2e else ("Responding" if stm_resp else "Not responding"), "#22C58B" if stm_resp else "#8592A6"),
            ("CAN data path", "Verified by ESP32 summary" if e2e else ("Partial" if connected else "Disconnected"), tag_col),
        ]

    topo_col, state_col = st.columns([1.65, 1.0], gap="medium")

    with topo_col:
        st.markdown(
            f"""
            <div class="ac-card" style="min-height:245px;">
                <div class="ac-card-title">
                    <span>System Hardware &amp; Communication Topology</span>
                    <span style="font-size:0.70rem;font-family:monospace;padding:2px 8px;border-radius:4px;border:1px solid {tag_col};color:{tag_col};">{mode_tag}</span>
                </div>
                <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px;margin-top:28px;font-family:monospace;font-size:0.78rem;">
                    <div style="background:#13243B;border:1px solid #31C8D2;border-radius:8px;padding:10px 12px;text-align:center;min-width:112px;">
                        <div style="color:#F2F6FC;font-weight:700;">Laptop</div>
                        <div style="color:#A7B5C8;font-size:0.68rem;">Workstation</div>
                    </div>
                    <div style="color:{c_usb};text-align:center;">&#8596;<br/><span style="font-size:0.66rem;">{usb_lbl}</span></div>
                    <div style="background:#13243B;border:1px solid {c_esp};border-radius:8px;padding:10px 12px;text-align:center;min-width:120px;">
                        <div style="color:#F2F6FC;font-weight:700;">ESP32 BMS</div>
                        <div style="color:#A7B5C8;font-size:0.68rem;">TX 0x180</div>
                    </div>
                    <div style="color:{c_can};text-align:center;">&#8596;<br/><span style="font-size:0.64rem;">TWAI</span></div>
                    <div style="background:#0B1E2E;border:1px solid {c_can};border-radius:8px;padding:10px 9px;text-align:center;min-width:96px;">
                        <div style="color:#F2F6FC;font-weight:700;">SN65HVD230</div>
                        <div style="color:#A7B5C8;font-size:0.65rem;">BMS Side</div>
                    </div>
                    <div style="color:{c_can};text-align:center;font-weight:700;">&#8596; CAN &#8596;<br/><span style="font-size:0.66rem;color:#A7B5C8;">{can_lbl}</span></div>
                    <div style="background:#0B1E2E;border:1px solid {c_stm};border-radius:8px;padding:10px 9px;text-align:center;min-width:96px;">
                        <div style="color:#F2F6FC;font-weight:700;">SN65HVD230</div>
                        <div style="color:#A7B5C8;font-size:0.65rem;">VCU Side</div>
                    </div>
                    <div style="color:{c_stm};text-align:center;">&#8596;<br/><span style="font-size:0.64rem;">bxCAN</span></div>
                    <div style="background:#13243B;border:1px solid {c_stm};border-radius:8px;padding:10px 12px;text-align:center;min-width:120px;">
                        <div style="color:#F2F6FC;font-weight:700;">STM32F103</div>
                        <div style="color:#A7B5C8;font-size:0.68rem;">VCU (0x181)</div>
                    </div>
                </div>
                <div style="margin-top:24px;font-size:0.75rem;color:#8592A6;border-top:1px dashed #1E3658;padding-top:9px;">
                    Path: <b>Laptop &#8644; ESP32</b> (USB Serial) &nbsp;|&nbsp; <b>ESP32 &#8644; SN65HVD230 &#8644; 500 kbps CAN 2.0 &#8644; SN65HVD230 &#8644; STM32F103</b>.
                    SN65HVD230 transceivers are passive physical-layer ICs; STM32 is verified strictly via received <code>0x181</code> CAN frames.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with state_col:
        render_kv_card(
            title="Device & Link Verification States",
            rows=device_states,
            badge_text="TRUTHFUL STATUS",
            badge_color=tag_col,
        )


def _sync_auto_detect_setting() -> None:
    """Sync Overview's control before app-level auto-connect processing."""
    st.session_state.auto_detect = bool(st.session_state.ov_autodetect)


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render PAGE 01 — System Overview (ECU Validation Command Centre)."""
    ports = discover_serial_ports()
    is_hw = isinstance(em.transport, SerialTransport)
    connected = em.transport.is_connected()
    mode = em.transport.mode
    bms = em.latest_bms
    vcu = em.latest_vcu
    active_dtcs = em.dtc_manager.get_active_dtcs()
    all_dtcs = em.dtc_manager.get_all_dtcs()

    # =========================================================================
    # SECTION A: HERO HEADER & WORKING OPERATING-MODE SELECTOR
    # =========================================================================
    h_left, h_right = st.columns([1.65, 1.15], gap="medium")
    with h_left:
        st.markdown(
            """
            <div class="ac-hero">
                <div class="ac-hero-title">AutoCore-CAN EV &mdash; ECU Validation Command Centre</div>
                <div class="ac-hero-sub">
                    Low-Cost EV ECU-in-the-Loop Validation, CAN Monitoring and Fault Response Analysis
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with h_right:
        m1, m2 = st.columns(2)
        with m1:
            if st.button(
                "SIMULATION MODE",
                key="ov_mode_sim",
                type="primary" if not is_hw else "secondary",
                use_container_width=True,
            ):
                if is_hw:
                    st.session_state.auto_stream = False
                    st.session_state["_sync_autopoll_widget"] = True
                    st.session_state.auto_detect = False
                    st.session_state.ov_autodetect = False
                    em.switch_transport(MockTransport(seed=42))
                    st.rerun()
        with m2:
            if st.button(
                "LIVE HARDWARE MODE",
                key="ov_mode_hw",
                type="primary" if is_hw else "secondary",
                use_container_width=True,
            ):
                if not is_hw:
                    st.session_state.auto_stream = False
                    st.session_state["_sync_autopoll_widget"] = True
                    st.session_state.auto_detect = True
                    st.session_state.ov_autodetect = True
                    preferred = select_preferred_serial_port(ports)
                    default_port = preferred.device if preferred else ""
                    em.switch_transport(SerialTransport(port=default_port))
                    st.rerun()

        a1, a2 = st.columns([1.1, 1.1])
        with a1:
            st.toggle(
                "AUTO-DETECT USB",
                key="ov_autodetect",
                on_change=_sync_auto_detect_setting,
                help="Automatically connect/reconnect to a detected USB-UART ESP32 device. Bluetooth COM ports are ignored.",
            )
        with a2:
            if not is_hw:
                if not connected:
                    if st.button("Start Simulator", type="primary", use_container_width=True, key="ov_start_sim"):
                        st.session_state.auto_detect = False
                        st.session_state.ov_autodetect = False
                        if em.transport.connect():
                            st.session_state.run_id = repo.start_test_run(
                                data_source=MODE_SIMULATION,
                                notes="Started from Page 01 Command Centre",
                            )
                            for _ in range(4):
                                batch = em.tick()
                                if batch.frames:
                                    repo.log_can_frames(batch.frames, run_id=st.session_state.run_id)
                            st.session_state.auto_stream = True
                            st.session_state["_sync_autopoll_widget"] = True
                            st.rerun()
                else:
                    if st.button("Step Simulation (1x)", use_container_width=True, key="ov_step_sim"):
                        batch = em.tick()
                        if batch.frames:
                            repo.log_can_frames(batch.frames, run_id=st.session_state.run_id)
                        st.rerun()
            else:
                if st.button("Open Hardware Setup →", use_container_width=True, key="ov_goto_hw"):
                    st.session_state.selected_page = "04 — Hardware & Connection"
                    st.rerun()

    if is_hw and not connected:
        reason = em.transport.last_disconnect_reason or "No verified ESP32 USB serial link established."
        st.warning(
            f"**LIVE HARDWARE MODE — DISCONNECTED:** {reason} "
            f"Detected physical COM ports: **{len(ports)}**. "
            "Open **04 — Hardware & Connection** to select your port and run the 8-step verification handshake, "
            "or click **SIMULATION MODE** above."
        )

    if st.session_state.get("baseline_notice"):
        passed_b, msg_b = st.session_state.baseline_notice
        if passed_b:
            st.success(msg_b)
        else:
            st.error(msg_b)

    # =========================================================================
    # SECTION B: CONNECTION STATUS & VISUAL TOPOLOGY
    # =========================================================================
    _render_topology_and_states(em, ports)

    # =========================================================================
    # SECTION C: 5 SYSTEM STATUS KPI CARDS
    # =========================================================================
    vcu_state = vcu.state if vcu is not None else VCUState.INIT
    if not connected:
        sys_val, sys_sub, sys_tone = ("SIMULATION IDLE" if not is_hw else "DISCONNECTED"), f"Source: {mode}", ("grey" if not is_hw else "red")
    elif vcu_state == VCUState.SIMULATED_SAFE_STATE:
        sys_val, sys_sub, sys_tone = "SAFE STATE ACTIVE", "Critical fault latched", "red"
    elif vcu_state == VCUState.WARNING or active_dtcs:
        sys_val, sys_sub, sys_tone = "COMMUNICATION WARN", f"{len(active_dtcs)} active DTC(s)", "amber"
    elif is_hw and not em.transport.is_end_to_end_verified():
        sys_val, sys_sub, sys_tone = "PARTIAL CONNECTION", "Awaiting 0x181 VCU", "amber"
    elif is_hw:
        sys_val, sys_sub, sys_tone = "CAN PATH VERIFIED", "Fresh ESP32 summary confirms VCU 0x181 response", "green"
    else:
        sys_val, sys_sub, sys_tone = "SIMULATION ACTIVE", "Synthetic loop nominal", "amber"

    bms_tx_ok = connected and bms is not None and em.active_fault_mode != "TIMEOUT"
    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        render_kpi_tile("Overall System Health", sys_val, sys_sub, tone=sys_tone)
    with k2:
        render_kpi_tile(
            "ESP32 BMS Status",
            "TX ACTIVE" if bms_tx_ok else ("TIMEOUT / NO TX" if connected else "OFFLINE"),
            f"0x180 | {_fmt_age(bms.timestamp) if bms else 'No frames'}",
            tone="cyan" if bms_tx_ok else ("red" if connected else "grey"),
        )
    with k3:
        render_kpi_tile(
            "STM32 VCU Status",
            vcu_state.name if (connected and vcu) else "NOT RESPONDING",
            f"0x181 | {_fmt_age(vcu.last_valid_rx_timestamp) if vcu else 'Never'}",
            tone="green" if (connected and vcu and vcu_state == VCUState.NORMAL) else ("red" if vcu_state == VCUState.SIMULATED_SAFE_STATE else "grey"),
        )
    with k4:
        if is_hw:
            summary_fresh = (
                em.transport.last_telemetry_ts is not None
                and (time.time() - em.transport.last_telemetry_ts) <= 2.0
            )
            tx_ok_count = int(getattr(em.transport, "can_tx_count", 0) or 0)
            vcu_rx_count = int(getattr(em.transport, "can_rx_count", 0) or 0)
            can_active = bool(
                connected and summary_fresh and tx_ok_count > 0
                and vcu_rx_count > 0 and em.transport.stm32_responding
            )
            can_value = "CAN PATH ACTIVE" if can_active else "CAN PATH UNVERIFIED"
            can_sub = (
                f"ESP32 summary: TX_OK {tx_ok_count:,} | VCU_RX {vcu_rx_count:,}; raw frames not streamed"
            )
        else:
            can_active = connected and len(em.can_frames) > 0
            can_value = "CAN BUS ACTIVE" if can_active else "NO ACTIVITY"
            can_sub = f"{len(em.can_frames)} buffered | {mode}"
        render_kpi_tile(
            "CAN Communication",
            can_value,
            can_sub,
            tone="blue" if can_active else "grey",
        )
    with k5:
        render_kpi_tile(
            "Active DTCs",
            str(len(active_dtcs)),
            f"Session total: {len(all_dtcs)} (resolved excluded)",
            tone="red" if len(active_dtcs) > 0 else "green",
        )

    # =========================================================================
    # SECTIONS D & E: BMS GENERATED TELEMETRY (0x180) vs VCU ACCEPTED STATE (0x181)
    # =========================================================================
    col_bms, col_vcu = st.columns(2, gap="medium")
    bms_hist = list(em.bms_history)

    bms_ts = [f.timestamp for f in em.can_frames if f.arbitration_id == CAN_ID_BMS_STATUS]
    bms_period_txt = "Unavailable"
    if len(bms_ts) >= 2:
        diffs = np.diff(bms_ts[-30:]) * 1000.0
        diffs = diffs[(diffs > 0) & (diffs < 5000)]
        if len(diffs) > 0:
            bms_period_txt = f"{np.mean(diffs):.1f} ms"

    with col_bms:
        st.markdown(f"#### BMS Generated Telemetry — ESP32 / CAN `0x180` (`{mode}`)")
        if is_hw and getattr(em.transport, "telemetry_schema_seen", False):
            st.caption(
                "Live USB summary is updating (see rolling counter and last-update age). "
                "In the current bench firmware, Normal-mode BMS setpoints are intentionally "
                "fixed at 372.4 V, 48.2 A and 82% SOC; these are simulated values, not "
                "measurements from physical battery sensors. Supported fault modes can "
                "change voltage/status while the stream remains live."
            )
        g1, g2, g3 = st.columns(3)
        with g1:
            st.plotly_chart(
                _make_gauge("Voltage", bms.voltage_v if bms else None, 200, 480, "V", "#31C8D2"),
                use_container_width=True,
                key="ov_gauge_v",
            )
        with g2:
            st.plotly_chart(
                _make_gauge("Current", bms.current_a if bms else None, -100, 150, "A", "#2563EB"),
                use_container_width=True,
                key="ov_gauge_i",
            )
        with g3:
            st.plotly_chart(
                _make_gauge("SOC", float(bms.soc_pct) if bms else None, 0, 100, "%", "#22C58B"),
                use_container_width=True,
                key="ov_gauge_soc",
            )

        bms_rows = [
            ("BMS Operating Status", bms.status.name if bms else "Awaiting 0x180", "#22C58B" if (bms and bms.status.name == "NORMAL") else ("#EF5350" if bms else "#8592A6")),
            ("Rolling Counter (Byte 6)", str(bms.rolling_counter) if bms else "—", "#F2F6FC"),
            ("Observed TX Period", bms_period_txt, "#31C8D2"),
            ("Last TX Timestamp / Age", f"{_fmt_ts(bms.timestamp)} ({_fmt_age(bms.timestamp)})" if bms else "Never", "#A7B5C8"),
        ]
        render_kv_card("ESP32 Generated Signal Metadata", bms_rows, badge_text=f"{mode} | 0x180", badge_color="#31C8D2")

        if bms_hist:
            fig_t = go.Figure(
                go.Scatter(
                    x=[datetime.fromtimestamp(x.timestamp).strftime("%H:%M:%S") for x in bms_hist[-40:]],
                    y=[x.voltage_v for x in bms_hist[-40:]],
                    mode="lines",
                    name="BMS Voltage (V)",
                    line=dict(color="#31C8D2", width=2),
                    fill="tozeroy",
                    fillcolor="rgba(49,200,210,0.10)",
                )
            )
            apply_dark_plotly_layout(fig_t, height=160, y_title="V")
            st.plotly_chart(fig_t, use_container_width=True, key="ov_bms_trend")

    with col_vcu:
        st.markdown(f"#### VCU Independently Accepted State — STM32 / CAN `0x181` (`{mode}`)")
        if vcu is None:
            vcu_rows = [
                ("VCU Operating State", "NOT RESPONDING", "#8592A6"),
                ("Last Accepted Voltage (Bytes 2–3)", "Awaiting 0x181", "#8592A6"),
                ("Last Accepted BMS Counter (Byte 5)", "—", "#8592A6"),
                ("Active Fault Flags (Byte 1)", "—", "#8592A6"),
                ("Simulated Torque Request (Byte 4)", "—", "#8592A6"),
                ("Last Valid RX Age", "Never", "#8592A6"),
                ("Validation Status", "UNVERIFIED", "#8592A6"),
            ]
        else:
            st_col = "#22C58B" if vcu.state == VCUState.NORMAL else ("#F4B740" if vcu.state == VCUState.WARNING else "#EF5350")
            val_ok = vcu.active_fault_flags == 0 and vcu.state == VCUState.NORMAL
            vcu_rows = [
                ("VCU Operating State (Byte 0)", vcu.state.name, st_col),
                ("Last Accepted Voltage (Bytes 2–3)", f"{vcu.last_accepted_voltage_v:.1f} V", "#31C8D2"),
                ("Last Accepted BMS Counter (Byte 5)", str(vcu.last_accepted_bms_counter), "#F2F6FC"),
                ("Active Fault Flags (Byte 1)", f"0x{vcu.active_fault_flags:02X}", "#EF5350" if vcu.active_fault_flags else "#22C58B"),
                ("Simulated Torque Request (Byte 4)", f"{vcu.simulated_torque_pct} %", "#F4B740"),
                ("Last Valid Response Age", f"{_fmt_ts(vcu.last_valid_rx_timestamp)} ({_fmt_age(vcu.last_valid_rx_timestamp)})", "#A7B5C8"),
                ("Validation Status", "PASS — NOMINAL" if val_ok else "FAULT DETECTED", "#22C58B" if val_ok else "#EF5350"),
            ]

        render_kv_card("STM32 Accepted Telemetry (0x181)", vcu_rows, badge_text=f"{mode} | 0x181", badge_color="#2563EB")

        st.markdown(
            """
            <div class="ac-gap-box">
                <b>Protocol Scope Notice (Locked 0x181):</b><br/>
                &bull; <b>VCU Accepted Current:</b> <code>NOT AVAILABLE IN CURRENT 0x181 PROTOCOL</code><br/>
                &bull; <b>VCU Accepted SOC:</b> <code>NOT AVAILABLE IN CURRENT 0x181 PROTOCOL</code><br/>
                BMS-generated current and SOC are never copied into this VCU panel.
            </div>
            """,
            unsafe_allow_html=True,
        )

    # =========================================================================
    # SECTIONS F & G: COMMUNICATION HEALTH + ACTIVE FAULTS & EVENTS
    # =========================================================================
    col_comm, col_faults = st.columns(2, gap="medium")
    frames = list(em.can_frames)
    vcu_ts = [f.timestamp for f in frames if f.arbitration_id == CAN_ID_VCU_STATUS]
    vcu_period_txt = "Unavailable"
    if len(vcu_ts) >= 2:
        vdiffs = np.diff(vcu_ts[-30:]) * 1000.0
        vdiffs = vdiffs[(vdiffs > 0) & (vdiffs < 5000)]
        if len(vdiffs) > 0:
            vcu_period_txt = f"{np.mean(vdiffs):.1f} ms"

    with col_comm:
        st.markdown("#### Communication Health")
        can_err_txt = (
            f"TEC={em.transport.can_tec}, REC={em.transport.can_rec}"
            if (is_hw and em.transport.can_tec is not None)
            else "N/A (current summary firmware does not report REC)" if is_hw
            else "N/A (simulation)"
        )
        if is_hw and getattr(em.transport, "telemetry_schema_seen", False):
            vcu_age = _fmt_age(vcu.last_valid_rx_timestamp) if vcu and vcu.last_valid_rx_timestamp else "No recent response"
            comm_rows = [
                ("Host-captured raw CAN frames", f"{len(frames)} (not emitted by current summary firmware)", "#8592A6"),
                ("ESP32-reported 0x180 TX successes", f"{getattr(em.transport, 'can_tx_count', 0):,}", "#31C8D2"),
                ("ESP32-reported 0x181 RX responses", f"{getattr(em.transport, 'can_rx_count', 0):,}", "#2563EB"),
                ("Last ESP32-reported VCU response", vcu_age, "#22C58B" if em.transport.stm32_responding else "#8592A6"),
            ]
            render_kv_card(
                "ESP32 Summary-Reported CAN Activity", comm_rows,
                badge_text="RAW FRAMES NOT STREAMED", badge_color="#8592A6",
            )
        else:
            comm_rows = [
                ("0x180 BMS Frames Observed", f"{len(bms_ts)} (Period: {bms_period_txt})", "#31C8D2"),
                ("0x181 VCU Frames Observed", f"{len(vcu_ts)} (Period: {vcu_period_txt})", "#2563EB"),
                ("Counter Progression (BMS → VCU)", f"{bms.rolling_counter if bms else '—'} → {vcu.last_accepted_bms_counter if vcu else '—'}", "#F2F6FC"),
                ("CAN Controller Error Counters", can_err_txt, "#8592A6"),
            ]
            render_kv_card("Host-Observed Bus Activity", comm_rows, badge_text="NO FABRICATED LOAD", badge_color="#8592A6")

        if frames:
            buckets: Dict[int, int] = defaultdict(int)
            for f in frames[-200:]:
                buckets[int(f.timestamp)] += 1
            secs = sorted(buckets.keys())[-25:]
            fig_rate = go.Figure(
                go.Scatter(
                    x=[datetime.fromtimestamp(s).strftime("%H:%M:%S") for s in secs],
                    y=[buckets[s] for s in secs],
                    mode="lines+markers",
                    name="Frames/s",
                    line=dict(color="#2563EB", width=2),
                    marker=dict(size=4, color="#31C8D2"),
                )
            )
            apply_dark_plotly_layout(fig_rate, height=165, y_title="msg/s")
            st.plotly_chart(fig_rate, use_container_width=True, key="ov_comm_rate")
        else:
            st.caption("Connect and stream to observe live CAN message rate.")

    with col_faults:
        st.markdown("#### Active Faults & DTC Registry")
        f_summary_rows = [
            ("Active DTCs (Unresolved)", str(len(active_dtcs)), "#EF5350" if active_dtcs else "#22C58B"),
            ("Session DTCs (Active + Resolved)", str(len(all_dtcs)), "#A7B5C8"),
            ("Active Fault Injection Mode", em.active_fault_mode, "#F4B740" if em.active_fault_mode != "NORMAL" else "#22C58B"),
        ]
        render_kv_card("Project-Defined DTC Summary (Non-OEM)", f_summary_rows, badge_text="LIVE REGISTRY", badge_color="#F4B740")

        if all_dtcs:
            dtc_df = pd.DataFrame(
                [
                    {
                        "Code": d.code,
                        "Severity": d.severity,
                        "Source": d.ecu,
                        "Status": "ACTIVE" if d.active else "RESOLVED",
                        "Count": d.occurrence_count,
                        "Last Seen": _fmt_ts(d.last_seen),
                    }
                    for d in sorted(all_dtcs, key=lambda x: x.last_seen, reverse=True)[:8]
                ]
            )
            st.dataframe(dtc_df, use_container_width=True, hide_index=True, height=190)
        else:
            st.info("No active or historical DTCs recorded in this session.")

    # =========================================================================
    # SECTION H: FUNCTIONAL QUICK ACTIONS
    # =========================================================================
    st.markdown("#### Quick Actions")
    q1, q2, q3, q4, q5, q6, q7 = st.columns(7)
    with q1:
        if st.button("Live CAN Monitor", use_container_width=True, key="qa_can"):
            st.session_state.selected_page = "02 — Live CAN Monitor"
            st.rerun()
    with q2:
        if st.button("Hardware Setup", use_container_width=True, key="qa_hw"):
            st.session_state.selected_page = "04 — Hardware & Connection"
            st.rerun()
    with q3:
        if st.button("Run Baseline Test", type="primary", use_container_width=True, disabled=not connected, key="qa_base"):
            engine = ECUValidationEngine(em)
            trace = engine.run_scenario("NORMAL")
            repo.save_test_result(
                scenario_name=trace.scenario_name,
                passed=trace.passed,
                expected_dtc=trace.expected_dtc,
                observed_dtcs=trace.observed_dtcs,
                expected_vcu_state=trace.expected_vcu_state,
                observed_vcu_state=trace.observed_vcu_state,
                detection_latency_ms=trace.detection_latency_ms,
                recovery_time_ms=trace.recovery_time_ms,
                notes=f"[QuickAction {trace.trace_id}] {trace.verdict_reason}",
                data_source=trace.data_source,
                run_id=st.session_state.get("run_id"),
            )
            st.session_state.baseline_notice = (
                trace.passed,
                f"Normal Baseline Test ({trace.trace_id}): {'PASS' if trace.passed else 'FAIL'} — {trace.verdict_reason}",
            )
            st.rerun()
    with q4:
        if st.button("Fault Injection", use_container_width=True, key="qa_fault"):
            st.session_state.selected_page = "05 — Fault Injection & Verification"
            st.rerun()
    with q5:
        if st.button("DTC Manager", use_container_width=True, key="qa_dtc"):
            st.session_state.selected_page = "06 — DTC Manager"
            st.rerun()
    with q6:
        if st.button("Guided Testing", use_container_width=True, key="qa_guide"):
            st.session_state.selected_page = "09 — Guided ECU Testing"
            st.rerun()
    with q7:
        if st.button("Test Reports", use_container_width=True, key="qa_rep"):
            st.session_state.selected_page = "10 — Test Reports"
            st.rerun()

    # =========================================================================
    # SECTION I: LIVE ACTIVITY STREAM
    # =========================================================================
    st.markdown("#### Live Activity Stream")
    ev_filter = st.selectbox(
        "Filter Activity Type",
        options=["ALL", "CAN", "VCU_STATE", "DTC", "TEST"],
        index=0,
        key="ov_act_filter",
    )

    activity_rows: List[dict] = []
    for f in list(em.can_frames)[-15:]:
        activity_rows.append(
            {
                "ts": f.timestamp,
                "Timestamp": _fmt_ts(f.timestamp),
                "Source": f"{f.data_source} ({f.direction})",
                "Event Type": "CAN",
                "Description": f"CAN {f.id_hex} [DLC {f.dlc}] {f.payload_hex}",
                "Status": f.status,
            }
        )
    for ts, prev_s, new_s in em.vcu_transitions[-10:]:
        activity_rows.append(
            {
                "ts": ts,
                "Timestamp": _fmt_ts(ts),
                "Source": "STM32_VCU",
                "Event Type": "VCU_STATE",
                "Description": f"VCU state transition: {prev_s} -> {new_s}",
                "Status": new_s,
            }
        )
    for d in all_dtcs:
        activity_rows.append(
            {
                "ts": d.last_seen,
                "Timestamp": _fmt_ts(d.last_seen),
                "Source": d.ecu,
                "Event Type": "DTC",
                "Description": f"{d.code} — {d.name} (count={d.occurrence_count})",
                "Status": "ACTIVE" if d.active else "RESOLVED",
            }
        )
    for tr in repo.get_test_results(limit=5):
        activity_rows.append(
            {
                "ts": tr["timestamp"],
                "Timestamp": _fmt_ts(tr["timestamp"]),
                "Source": tr["data_source"],
                "Event Type": "TEST",
                "Description": f"Validation {tr['scenario_name']} -> {tr['observed_vcu_state']}",
                "Status": "PASS" if tr["passed"] else "FAIL",
            }
        )

    if ev_filter != "ALL":
        activity_rows = [r for r in activity_rows if r["Event Type"] == ev_filter]

    activity_rows.sort(key=lambda x: x["ts"], reverse=True)
    if activity_rows:
        disp_df = pd.DataFrame(activity_rows[:25]).drop(columns=["ts"])
        st.dataframe(disp_df, use_container_width=True, hide_index=True, height=220)
    else:
        st.caption("No activity events recorded yet. Click **Start Simulator** above to begin.")