"""PAGE 05 — Fault Injection & ECU Validation for AutoCore-CAN EV."""

from dataclasses import asdict, is_dataclass
from datetime import datetime
import json
import time
from typing import Any, Dict, List, Optional, Tuple
import streamlit as st

import config.settings as app_settings
from config.can_protocol import CAN_ID_BMS_STATUS, CAN_ID_VCU_STATUS
from core.event_manager import EventManager
from core.traceability import FaultTraceRecord
from core.ui_theme import render_kv_card
from core.validation import ECUValidationEngine, SCENARIO_SPECS
from database.repositories import AutoCoreRepository

# Read configured limits safely without hardcoding unapproved constants
CFG_V_MIN: float = float(getattr(app_settings, "VOLTAGE_MIN_V", 250.0))
CFG_V_MAX: float = float(getattr(app_settings, "VOLTAGE_MAX_V", 420.0))
CFG_TIMEOUT_MS: int = int(getattr(app_settings, "BMS_TIMEOUT_MS", 500))

SCENARIO_UI_META: Dict[str, Dict[str, str]] = {
    "NORMAL": {
        "icon": "◉",
        "label": "Normal Operation",
        "param": "Nominal 100 ms BMS Stream",
        "threshold": f"{CFG_V_MIN:.0f}–{CFG_V_MAX:.0f} V | SOC 0–100%",
        "frame_id": "0x180 (BMS Telemetry)",
    },
    "TIMEOUT": {
        "icon": "⏱",
        "label": "BMS Timeout (C00101)",
        "param": "Suspend Periodic 0x180 TX",
        "threshold": f"> {CFG_TIMEOUT_MS} ms without 0x180",
        "frame_id": "0x180 (TX Suspended)",
    },
    "INVALID_VOLTAGE": {
        "icon": "⚡",
        "label": "Invalid Battery Voltage (C00102)",
        "param": "Out-of-Range Pack Voltage",
        "threshold": f"< {CFG_V_MIN:.1f} V or > {CFG_V_MAX:.1f} V",
        "frame_id": "0x180 (BMS Telemetry)",
    },
    "INVALID_SOC": {
        "icon": "%",
        "label": "Invalid SOC (Flag Only)",
        "param": "SOC = 101% (Out of Range)",
        "threshold": "> 100% SOC Byte",
        "frame_id": "0x180 (BMS Telemetry)",
    },
    "REPEAT_COUNTER": {
        "icon": "⇄",
        "label": "Rolling-Counter Mismatch (C00103)",
        "param": "Frozen / Non-Incrementing Counter",
        "threshold": "Byte 6 != (Prev + 1) mod 256",
        "frame_id": "0x180 (BMS Telemetry)",
    },
    "UNKNOWN_ID": {
        "icon": "ID",
        "label": "Unknown CAN ID (C00104)",
        "param": "Inject Unauthorized 11-Bit ID",
        "threshold": "ID not in {0x180, 0x181, 0x700, 0x708}",
        "frame_id": "Unknown Standard 11-bit ID",
    },
    "FLOOD": {
        "icon": "∿",
        "label": "Abnormal Frequency (C00105)",
        "param": "High-Rate Burst Injection",
        "threshold": "Inter-arrival time below min limit",
        "frame_id": "0x180 (High-Rate Burst)",
    },
    "STALE_SEQUENCE": {
        "icon": "↻",
        "label": "Stale Sequence (C00106)",
        "param": "Repeated Identical 8-Byte Payload",
        "threshold": "Frozen payload across frames",
        "frame_id": "0x180 (BMS Telemetry)",
    },
    "RECOVERY": {
        "icon": "⟳",
        "label": "Communication Recovery",
        "param": "Timeout -> Restore Nominal 0x180",
        "threshold": "Return to NORMAL & clear active fault",
        "frame_id": "0x180 -> 0x181 Recovery",
    },
}


def _fmt_ts(ts: Optional[float]) -> str:
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3]


def _serialize_trace(trace: FaultTraceRecord, extra: Dict[str, Any]) -> str:
    """Safely convert a FaultTraceRecord into auditable JSON."""
    if is_dataclass(trace):
        payload = asdict(trace)
    else:
        payload = dict(vars(trace))
    payload["exported_at"] = datetime.now().isoformat()
    payload["evidence_snapshot"] = extra
    return json.dumps(payload, indent=2, default=str)


def _capture_evidence_snapshot(em: EventManager, scenario_key: str) -> Dict[str, Any]:
    """Capture actual latest CAN frame and VCU state right after scenario execution."""
    latest_bms_frame = None
    latest_vcu_frame = None
    latest_unknown_frame = None
    for f in reversed(list(em.can_frames)[-40:]):
        if f.arbitration_id == CAN_ID_BMS_STATUS and latest_bms_frame is None:
            latest_bms_frame = f
        elif f.arbitration_id == CAN_ID_VCU_STATUS and latest_vcu_frame is None:
            latest_vcu_frame = f
        elif f.arbitration_id not in (CAN_ID_BMS_STATUS, CAN_ID_VCU_STATUS, 0x700, 0x708) and latest_unknown_frame is None:
            latest_unknown_frame = f

    ref_frame = latest_unknown_frame if (scenario_key == "UNKNOWN_ID" and latest_unknown_frame) else latest_bms_frame
    vcu = em.latest_vcu
    return {
        "captured_at": time.time(),
        "injected_frame_id": ref_frame.id_hex if ref_frame else "None",
        "injected_raw_hex": ref_frame.payload_hex if ref_frame else "—",
        "vcu_frame_hex": latest_vcu_frame.payload_hex if latest_vcu_frame else "—",
        "observed_torque_pct": vcu.simulated_torque_pct if vcu is not None else None,
        "accepted_voltage_v": vcu.last_accepted_voltage_v if vcu is not None else None,
    }


def _render_verdict_banner(trace: Optional[FaultTraceRecord], connected: bool, mode: str) -> None:
    """Render top-right PASS / FAIL / READY banner matching the reference design."""
    if trace is None:
        st.markdown(
            f"""
            <div style="background:linear-gradient(90deg,#0E1B2F 0%,#13243B 100%);
                        border:1px solid #2A4365;border-left:4px solid #31C8D2;
                        border-radius:9px;padding:14px 18px;margin-bottom:12px;">
                <div style="font-size:1.05rem;font-weight:700;color:#F2F6FC;">
                    READY &mdash; Select a Scenario &amp; Click Start Validation Test
                </div>
                <div style="font-size:0.80rem;color:#A7B5C8;margin-top:4px;font-family:monospace;">
                    Mode: {mode} &nbsp;&bull;&nbsp; Transport: {"CONNECTED" if connected else "DISCONNECTED (Connect in Sidebar or Page 04)"}
                    &nbsp;&bull;&nbsp; PASS is granted strictly on verified VCU evidence.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return

    lat_txt = f"{trace.detection_latency_ms:.1f} ms" if trace.detection_latency_ms is not None else "N/A"
    dtc_txt = ", ".join(trace.observed_dtcs) if trace.observed_dtcs else "None"

    if trace.passed:
        bg = "linear-gradient(90deg, rgba(16,185,129,0.20) 0%, rgba(14,27,47,0.95) 100%)"
        bd = "#22C58B"
        icon = "&#10004;"
        title = f"PASS &mdash; {trace.scenario_name} (Verified ECU Evidence)"
        sub = (
            f"{trace.verdict_reason} &nbsp;&bull;&nbsp; Detection Latency: {lat_txt} "
            f"&nbsp;&bull;&nbsp; VCU State: {trace.observed_vcu_state} &nbsp;&bull;&nbsp; "
            f"DTC: {dtc_txt} &nbsp;&bull;&nbsp; Source: {trace.data_source}"
        )
    else:
        bg = "linear-gradient(90deg, rgba(239,83,80,0.22) 0%, rgba(14,27,47,0.95) 100%)"
        bd = "#EF5350"
        icon = "&#10006;"
        title = f"FAIL &mdash; {trace.scenario_name} (Verification Mismatch)"
        sub = (
            f"{trace.verdict_reason} &nbsp;&bull;&nbsp; Observed State: {trace.observed_vcu_state} "
            f"&nbsp;&bull;&nbsp; Observed DTC: {dtc_txt} &nbsp;&bull;&nbsp; Source: {trace.data_source}"
        )

    st.markdown(
        f"""
        <div style="background:{bg};border:1px solid {bd};border-radius:9px;
                    padding:14px 18px;margin-bottom:12px;display:flex;align-items:center;gap:14px;">
            <div style="width:36px;height:36px;border-radius:50%;border:2px solid {bd};
                        display:flex;align-items:center;justify-content:center;
                        font-size:1.05rem;font-weight:800;color:{bd};flex-shrink:0;">{icon}</div>
            <div>
                <div style="font-size:1.05rem;font-weight:700;color:{bd};">{title}</div>
                <div style="font-size:0.78rem;color:#CBD5E1;margin-top:3px;font-family:monospace;">{sub}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_lifecycle_timeline(trace: Optional[FaultTraceRecord], snap: Dict[str, Any]) -> None:
    """Render 7-node Fault-to-Response Lifecycle Timeline matching reference layout."""
    if trace is None:
        nodes = [
            ("BASELINE", "—", "Nominal 100 ms", False),
            ("INJECTION", "—", "Awaiting Run", False),
            ("CAN_TX", "—", "Frame 0x180", False),
            ("STM32_DETECT", "—", "VCU Rule Check", False),
            ("DTC_SET", "—", "DTC Registry", False),
            ("VCU_RESPONSE", "—", "State / Torque", False),
            ("VERDICT", "—", "Pending", False),
        ]
    else:
        ts_str = _fmt_ts(snap.get("captured_at"))
        lat_str = f"{trace.detection_latency_ms:.1f} ms" if trace.detection_latency_ms is not None else "N/A"
        dtc_str = trace.observed_dtcs[0] if trace.observed_dtcs else "None"
        trq = snap.get("observed_torque_pct")
        trq_str = f"Trq={trq}%" if trq is not None else trace.observed_vcu_state
        verdict_lbl = f"PASS ({lat_str})" if trace.passed else "FAIL"
        nodes = [
            ("BASELINE", ts_str, "Nom. 100 ms", True),
            ("INJECTION", ts_str, trace.scenario_name, True),
            ("CAN_TX", ts_str, f"ID {snap.get('injected_frame_id', '0x180')}", True),
            ("STM32_DETECT", ts_str, f"Flags 0x{trace.observed_fault_flags:02X}", True),
            ("DTC_SET", ts_str, dtc_str, bool(trace.observed_dtcs)),
            ("VCU_RESPONSE", ts_str, f"{trace.observed_vcu_state} ({trq_str})", True),
            ("VERDICT", ts_str, verdict_lbl, trace.passed),
        ]

    items_html = []
    for idx, (label, ts_val, detail, active) in enumerate(nodes):
        if trace is not None and label == "VERDICT" and not trace.passed:
            col = "#EF5350"
        elif active:
            col = "#22C58B" if label == "VERDICT" else "#31C8D2"
        else:
            col = "#475569"

        node_html = (
            f'<div style="flex:1;min-width:92px;text-align:center;">'
            f'  <div style="width:16px;height:16px;border-radius:50%;margin:0 auto 6px auto;'
            f'              border:2px solid {col};background:{"rgba(49,200,210,0.22)" if active else "#07111F"};"></div>'
            f'  <div style="font-family:monospace;font-size:0.70rem;font-weight:700;color:#F2F6FC;">{label}</div>'
            f'  <div style="font-family:monospace;font-size:0.65rem;color:#8592A6;margin-top:2px;">{ts_val}</div>'
            f'  <div style="font-family:monospace;font-size:0.66rem;color:{col};margin-top:1px;">{detail}</div>'
            f'</div>'
        )
        items_html.append(node_html)
        if idx < len(nodes) - 1:
            items_html.append(
                '<div style="color:#334155;font-size:0.95rem;padding-bottom:28px;font-weight:700;">&rarr;</div>'
            )

    st.markdown(
        f"""
        <div class="ac-card" style="padding:14px 16px;margin-top:6px;">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:4px;overflow-x:auto;padding:6px 2px;">
                {"".join(items_html)}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render PAGE 05 — Fault Injection & ECU Validation."""
    st.markdown(
        '<div style="font-size:0.74rem;color:#8592A6;margin-bottom:2px;">'
        'ECU-in-the-Loop Validation Workstation / <span style="color:#A7B5C8;">Fault Injection</span></div>'
        '<div style="font-size:1.35rem;font-weight:700;color:#F2F6FC;margin-bottom:8px;">05. Fault Injection &amp; ECU Validation</div>',
        unsafe_allow_html=True,
    )

    with st.expander("ℹ What is Fault Injection & ECU Validation & why is it important?", expanded=False):
        st.markdown(
            "- **Purpose:** Injects controlled EV communication and signal faults on the **ESP32 BMS (`0x180`)** and verifies that the **STM32 VCU (`0x181`)** detects the fault, logs the expected DTC (`C00101`–`C00106`), and enters `WARNING` or `SIMULATED_SAFE_STATE` (`0%` torque).\n"
            "- **Why it matters:** This is the core ECU-in-the-Loop proof of **AutoCore-CAN EV**. A scenario is marked `PASS` *only* when actual observed VCU state, fault flags, and DTCs match the specification.\n"
            "- **How to use:** Pick any scenario on the left, review its specification, click **▶ Start Validation Test**, inspect the ESP32 vs. STM32 comparison and lifecycle timeline on the right, and export the JSON trace."
        )

    scenario_keys = list(SCENARIO_SPECS.keys())
    if "fi_selected_scenario" not in st.session_state or st.session_state.fi_selected_scenario not in SCENARIO_SPECS:
        st.session_state.fi_selected_scenario = "INVALID_VOLTAGE" if "INVALID_VOLTAGE" in SCENARIO_SPECS else scenario_keys[0]
    if "fi_last_trace" not in st.session_state:
        st.session_state.fi_last_trace = None
    if "fi_last_snap" not in st.session_state:
        st.session_state.fi_last_snap = {}

    connected = em.transport.is_connected()
    mode = em.transport.mode
    sel_key: str = st.session_state.fi_selected_scenario
    spec = SCENARIO_SPECS[sel_key]
    ui_meta = SCENARIO_UI_META.get(
        sel_key,
        {"icon": "•", "label": spec.title, "param": spec.key, "threshold": "Configured limit", "frame_id": "0x180"},
    )

    col_left, col_right = st.columns([0.92, 1.68], gap="medium")

    # =========================================================================
    # LEFT PANEL: ECU Fault Scenarios + Scenario Specification + Start / Stop
    # =========================================================================
    with col_left:
        st.markdown(
            '<div class="ac-card" style="padding:12px 14px;margin-bottom:8px;">'
            '<div class="ac-card-title" style="margin-bottom:2px;border-bottom:none;padding-bottom:0;">'
            '<span>ECU Fault Scenarios</span>'
            f'<span style="font-size:0.68rem;font-family:monospace;color:#31C8D2;">{len(scenario_keys)} Tests</span>'
            '</div></div>',
            unsafe_allow_html=True,
        )

        for key in scenario_keys:
            meta = SCENARIO_UI_META.get(key, {"icon": "•", "label": SCENARIO_SPECS[key].title})
            is_sel = key == sel_key
            if st.button(
                f"{meta['icon']}  {meta['label']}",
                key=f"fi_scen_{key}",
                type="primary" if is_sel else "secondary",
                use_container_width=True,
            ):
                st.session_state.fi_selected_scenario = key
                st.rerun()

        exp_state_name = spec.expected_vcu_state.name if hasattr(spec.expected_vcu_state, "name") else str(spec.expected_vcu_state)
        exp_dtc_name = spec.expected_dtc if spec.expected_dtc else "None (Flag / Nominal)"
        st.markdown(
            f"""
            <div class="ac-card" style="margin-top:10px;padding:12px 14px;">
                <div class="ac-card-title" style="margin-bottom:7px;">
                    <span>Scenario Specification</span>
                    <span style="font-size:0.68rem;font-family:monospace;color:#8592A6;">{spec.key}</span>
                </div>
                <div style="font-size:0.78rem;color:#CBD5E1;line-height:1.45;margin-bottom:8px;">
                    <b>Objective:</b> {spec.description}<br/>
                    <span style="color:#8592A6;"><b>Preconditions:</b> CAN Bus Active &middot; Nominal 100 ms loop &middot; State: NORMAL</span>
                </div>
                <div style="display:flex;justify-content:space-between;align-items:center;font-size:0.76rem;margin-bottom:5px;">
                    <span style="color:#A7B5C8;">Expected VCU State:</span>
                    <span style="font-family:monospace;font-weight:700;padding:2px 7px;border-radius:4px;
                                 background:rgba(244,183,64,0.16);border:1px solid #F4B740;color:#F4B740;">{exp_state_name}</span>
                </div>
                <div style="display:flex;justify-content:space-between;align-items:center;font-size:0.76rem;">
                    <span style="color:#A7B5C8;">Expected DTC:</span>
                    <span style="font-family:monospace;font-weight:700;padding:2px 7px;border-radius:4px;
                                 background:rgba(239,83,80,0.16);border:1px solid #EF5350;color:#FCA5A5;">{exp_dtc_name}</span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        b_run, b_stop = st.columns([1.45, 0.85], gap="small")
        with b_run:
            if st.button(
                "▶ Start Validation Test",
                type="primary",
                use_container_width=True,
                disabled=not connected,
                key="fi_btn_start",
            ):
                engine = ECUValidationEngine(em)
                trace = engine.run_scenario(sel_key)
                snap = _capture_evidence_snapshot(em, sel_key)

                # Persist verified evidence into SQLite
                run_id = st.session_state.get("run_id")
                repo.save_test_result(
                    scenario_name=trace.scenario_name,
                    passed=trace.passed,
                    expected_dtc=trace.expected_dtc,
                    observed_dtcs=trace.observed_dtcs,
                    expected_vcu_state=trace.expected_vcu_state,
                    observed_vcu_state=trace.observed_vcu_state,
                    detection_latency_ms=trace.detection_latency_ms,
                    recovery_time_ms=trace.recovery_time_ms,
                    notes=f"[{trace.trace_id}] {trace.verdict_reason}",
                    data_source=trace.data_source,
                    run_id=run_id,
                )
                for dtc in em.dtc_manager.get_all_dtcs():
                    repo.upsert_dtc(dtc, run_id=run_id)

                st.session_state.fi_last_trace = trace
                st.session_state.fi_last_snap = snap
                st.rerun()

        with b_stop:
            if st.button("■ Stop", use_container_width=True, disabled=not connected, key="fi_btn_stop"):
                em.set_fault_mode("NORMAL")
                em.tick()
                st.rerun()

        if not connected:
            st.caption("Connect Simulation (Sidebar) or Physical Hardware (**Page 04**) to execute tests.")

    # =========================================================================
    # RIGHT PANEL: Verdict Banner + Side-by-Side Comparison + Lifecycle Timeline
    # =========================================================================
    with col_right:
        trace: Optional[FaultTraceRecord] = st.session_state.fi_last_trace
        snap: Dict[str, Any] = st.session_state.fi_last_snap

        _render_verdict_banner(trace, connected, mode)

        st.markdown(
            '<div style="font-size:0.94rem;font-weight:700;color:#F2F6FC;margin:2px 0 8px 0;">'
            'ECU Validation Comparison</div>',
            unsafe_allow_html=True,
        )

        cmp_left, cmp_right = st.columns(2, gap="medium")

        with cmp_left:
            active_meta = SCENARIO_UI_META.get(trace.scenario_name, ui_meta) if trace else ui_meta
            esp_rows: List[Tuple[str, str, str]] = [
                ("Injected Scenario", trace.scenario_name if trace else sel_key, "#31C8D2"),
                ("Injected Parameter", active_meta["param"], "#F2F6FC"),
                ("Configured Threshold", active_meta["threshold"], "#A7B5C8"),
                ("Observed Raw CAN Hex", snap.get("injected_raw_hex", "—") if trace else "—", "#31C8D2"),
                ("Execution Timestamp", _fmt_ts(snap.get("captured_at")) if trace else "—", "#A7B5C8"),
                ("Command Status", f"EXECUTED ({trace.data_source})" if trace else "IDLE", "#22C58B" if trace else "#8592A6"),
                ("Target CAN Frame ID", active_meta["frame_id"], "#F2F6FC"),
            ]
            render_kv_card(
                title="ESP32 Command Accepted",
                rows=esp_rows,
                badge_text="TX / INJECT",
                badge_color="#31C8D2",
            )

        with cmp_right:
            if trace is None:
                stm_rows: List[Tuple[str, str, str]] = [
                    ("Observed VCU State", "Awaiting Test Run", "#8592A6"),
                    ("Observed Torque Request", "—", "#8592A6"),
                    ("Recorded DTC(s)", "—", "#8592A6"),
                    ("Detection Latency", "—", "#8592A6"),
                    ("Recovery Time", "—", "#8592A6"),
                    ("Active Fault Flags", "—", "#8592A6"),
                    ("Validation Verdict", "NOT RUN", "#8592A6"),
                ]
                stm_badge = "PENDING"
                stm_col = "#8592A6"
            else:
                trq = snap.get("observed_torque_pct")
                trq_txt = f"{trq} %" + (" (Cutoff)" if trq == 0 else "") if trq is not None else "N/A"
                dtc_txt = ", ".join(trace.observed_dtcs) if trace.observed_dtcs else "None"
                lat_txt = f"{trace.detection_latency_ms:.2f} ms" if trace.detection_latency_ms is not None else "N/A"
                rec_txt = f"{trace.recovery_time_ms:.2f} ms" if trace.recovery_time_ms is not None else "N/A"
                st_col = "#22C58B" if trace.observed_vcu_state == "NORMAL" else ("#F4B740" if trace.observed_vcu_state == "WARNING" else "#EF5350")
                stm_rows = [
                    ("Observed VCU State", trace.observed_vcu_state, st_col),
                    ("Observed Torque Request", trq_txt, "#F4B740"),
                    ("Recorded DTC(s)", dtc_txt, "#FCA5A5" if trace.observed_dtcs else "#22C58B"),
                    ("Detection Latency", lat_txt, "#31C8D2"),
                    ("Recovery Time", rec_txt, "#22C58B"),
                    ("Active Fault Flags", f"0x{trace.observed_fault_flags:02X}", "#EF5350" if trace.observed_fault_flags else "#22C58B"),
                    ("Validation Verdict", "VERIFIED PASS" if trace.passed else "FAIL — MISMATCH", "#22C58B" if trace.passed else "#EF5350"),
                ]
                stm_badge = "VERIFIED PASS" if trace.passed else "FAIL"
                stm_col = "#22C58B" if trace.passed else "#EF5350"

            render_kv_card(
                title="STM32 Fault Detected",
                rows=stm_rows,
                badge_text=stm_badge,
                badge_color=stm_col,
            )

        # Lifecycle Timeline Header + Export JSON Trace button
        tl_h, tl_btn = st.columns([2.2, 0.9], gap="small")
        with tl_h:
            trace_label = f"Trace {trace.trace_id}" if trace else "No Active Trace"
            st.markdown(
                f'<div style="font-size:0.92rem;font-weight:700;color:#F2F6FC;padding-top:6px;">'
                f'Fault-to-Response Lifecycle Timeline <span style="color:#31C8D2;font-family:monospace;">({trace_label})</span></div>',
                unsafe_allow_html=True,
            )
        with tl_btn:
            if trace is not None:
                st.download_button(
                    "⬇ Export JSON Trace",
                    data=_serialize_trace(trace, snap).encode("utf-8"),
                    file_name=f"autocore_trace_{trace.trace_id}.json",
                    mime="application/json",
                    use_container_width=True,
                    key="fi_btn_json",
                )
            else:
                st.button("⬇ Export JSON Trace", disabled=True, use_container_width=True, key="fi_btn_json_dis")

        _render_lifecycle_timeline(trace, snap)