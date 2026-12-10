"""Page 1 — System Overview (Showcase-4 Layout) for AutoCore-CAN EV."""

from datetime import datetime
import time
import streamlit as st

from config.can_protocol import VCUState
from config.settings import MODE_SIMULATION
from core.event_manager import EventManager
from core.ui_theme import render_kpi_tile, render_kv_card
from database.repositories import AutoCoreRepository


def _fmt_ts(ts: float | None) -> str:
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3]


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render Page 1: System Overview matching Showcase-4."""
    st.markdown("### System Overview")

    summary = em.get_summary()
    connected = bool(summary["connected"])
    mode = str(summary["mode"])
    active_dtcs = em.dtc_manager.get_active_dtcs()
    all_dtcs = em.dtc_manager.get_all_dtcs()
    recent_tests = repo.get_test_results(limit=1)

    vcu = em.latest_vcu
    bms = em.latest_bms
    vcu_state = vcu.state if vcu is not None else VCUState.INIT

    # --- Top 4 Colored Status KPI Tiles ---
    if not connected:
        sys_val, sys_sub, sys_tone = "Offline", "Connect transport", "amber"
    elif vcu_state == VCUState.SIMULATED_SAFE_STATE:
        sys_val, sys_sub, sys_tone = "Safe State", "Critical fault active", "red"
    elif vcu_state == VCUState.WARNING or active_dtcs:
        sys_val, sys_sub, sys_tone = "Warning", "Fault detected", "amber"
    else:
        sys_val, sys_sub, sys_tone = "Healthy", "Nominal CAN loop", "green"

    bms_active = connected and bms is not None and em.active_fault_mode != "TIMEOUT"
    fault_tone = "red" if len(active_dtcs) > 0 else "amber"

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_tile("System Status", sys_val, sys_sub, tone=sys_tone)
    with k2:
        render_kpi_tile(
            "BMS (ESP32)",
            "Active" if bms_active else "No TX / Idle",
            "CAN ID 0x180 (100 ms)",
            tone="blue" if bms_active else "amber",
        )
    with k3:
        render_kpi_tile(
            "VCU (STM32)",
            vcu_state.name if connected else "Offline",
            "CAN ID 0x181",
            tone="red" if vcu_state == VCUState.SIMULATED_SAFE_STATE else "indigo",
        )
    with k4:
        render_kpi_tile(
            "Active Faults",
            str(len(active_dtcs)),
            f"Total Session DTCs: {len(all_dtcs)}",
            tone=fault_tone,
        )

    # --- Side-by-Side Separated Cards: ESP32 BMS vs STM32 VCU ---
    col_bms, col_vcu = st.columns(2, gap="medium")

    with col_bms:
        if bms is None:
            bms_rows = [("Status", "Waiting for BMS transmission...", "#94A3B8")]
        else:
            bms_color = "#34D399" if bms.status.name == "NORMAL" else "#F87171"
            bms_rows = [
                ("Voltage (Generated)", f"{bms.voltage_v:.1f} V", "#38BDF8"),
                ("Current (Generated)", f"{bms.current_a:.1f} A", "#38BDF8"),
                ("State of Charge (SOC)", f"{bms.soc_pct} %", "#34D399"),
                ("BMS Status", bms.status.name, bms_color),
                ("Rolling Counter", str(bms.rolling_counter), "#F1F5F9"),
                ("Last TX Timestamp", _fmt_ts(bms.timestamp), "#94A3B8"),
            ]
        render_kv_card(
            title="BMS Information (ESP32 — Generated)",
            rows=bms_rows,
            badge_text=f"{mode} | 0x180",
            badge_color="#38BDF8",
        )

    with col_vcu:
        if vcu is None:
            vcu_rows = [("Status", "Waiting for VCU validation frame...", "#94A3B8")]
        else:
            state_color = (
                "#34D399"
                if vcu.state == VCUState.NORMAL
                else ("#FBBF24" if vcu.state == VCUState.WARNING else "#F87171")
            )
            age_ms = (
                f"{(time.time() - vcu.last_valid_rx_timestamp) * 1000.0:.0f} ms ago"
                if vcu.last_valid_rx_timestamp is not None
                else "Never"
            )
            vcu_rows = [
                ("VCU Operating State", vcu.state.name, state_color),
                ("Last Accepted Voltage", f"{vcu.last_accepted_voltage_v:.1f} V", "#38BDF8"),
                (
                    "Last Accepted Current",
                    f"{vcu.last_accepted_current_a:.1f} A"
                    if vcu.last_accepted_current_a is not None
                    else "—",
                    "#38BDF8",
                ),
                (
                    "Last Accepted SOC",
                    f"{vcu.last_accepted_soc_pct} %"
                    if vcu.last_accepted_soc_pct is not None
                    else "—",
                    "#34D399",
                ),
                ("Simulated Torque Request", f"{vcu.simulated_torque_pct} %", "#FBBF24"),
                ("Last Accepted BMS Counter", str(vcu.last_accepted_bms_counter), "#F1F5F9"),
                ("Active Fault Flags", f"0x{vcu.active_fault_flags:02X}", "#F87171" if vcu.active_fault_flags else "#34D399"),
                ("Last Valid CAN RX", f"{_fmt_ts(vcu.last_valid_rx_timestamp)} ({age_ms})", "#94A3B8"),
            ]
        render_kv_card(
            title="VCU Information (STM32 — Accepted)",
            rows=vcu_rows,
            badge_text=f"{mode} | 0x181",
            badge_color="#818CF8",
        )

    # --- Bottom Status Strip (CAN Bus + Latest Event + Latest Test) ---
    s1, s2 = st.columns(2, gap="medium")
    with s1:
        bus_txt = (
            "Connected (500 kbps Classical CAN 2.0 — Synthetic)"
            if (connected and mode == MODE_SIMULATION)
            else ("Connected (500 kbps Classical CAN 2.0)" if connected else "Disconnected")
        )
        bus_color = "#34D399" if connected else "#F87171"
        st.markdown(
            f'<div class="ac-strip"><b>CAN Bus:</b> '
            f'<span style="color:{bus_color};font-family:monospace;">{bus_txt}</span> | '
            f'Buffered Frames: <b>{len(em.can_frames)}</b></div>',
            unsafe_allow_html=True,
        )

    with s2:
        if em.latest_dtc is not None:
            dtc = em.latest_dtc
            evt_txt = f"{dtc.code} — {dtc.name} ({'ACTIVE' if dtc.active else 'RESOLVED'})"
            evt_color = "#F87171" if dtc.active else "#34D399"
        else:
            evt_txt = "Normal Operation — No DTCs triggered"
            evt_color = "#34D399"

        test_txt = (
            f"{recent_tests[0]['scenario_name']} ({'PASS' if recent_tests[0]['passed'] else 'FAIL'})"
            if recent_tests
            else "No test saved yet"
        )
        st.markdown(
            f'<div class="ac-strip"><b>Latest Event:</b> '
            f'<span style="color:{evt_color};">{evt_txt}</span> | '
            f'<b>Last Test:</b> {test_txt}</div>',
            unsafe_allow_html=True,
        )