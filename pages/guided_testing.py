"""PAGE 09 — Guided ECU Testing Workflow (7-Step State Machine) for AutoCore-CAN EV."""

from datetime import datetime
import time
from typing import Dict, List, Optional, Tuple
import pandas as pd
import streamlit as st

from communication.mock_transport import MockTransport
from communication.serial_transport import (
    SerialTransport,
    discover_serial_ports,
    select_preferred_serial_port,
)
from config.can_protocol import VCUState
from config.settings import MODE_SIMULATION
from core.event_manager import EventManager
from core.traceability import FaultTraceRecord
from core.ui_theme import render_kpi_tile, render_kv_card
from core.validation import ECUValidationEngine, SCENARIO_SPECS
from database.repositories import AutoCoreRepository

PLAIN_EXPLANATIONS: Dict[str, str] = {
    "NORMAL": (
        "The ESP32 BMS sends healthy battery telemetry (0x180) every 100 ms. "
        "The STM32 VCU validates every signal, stays in NORMAL state, keeps 0 active DTCs, and maintains nominal torque."
    ),
    "TIMEOUT": (
        "The ESP32 stops transmitting periodic 0x180 frames. Once the VCU timeout window expires without fresh BMS data, "
        "the STM32 latches C00101 and transitions to SIMULATED_SAFE_STATE (0% torque) so the vehicle does not drive blind."
    ),
    "INVALID_VOLTAGE": (
        "The BMS transmits an out-of-range pack voltage outside configured safety limits. "
        "The VCU rejects the corrupted value—preserving its last safe accepted voltage—latches C00102, and drops torque to 0%."
    ),
    "INVALID_SOC": (
        "The BMS sends an impossible State of Charge (>100%, e.g., 101%). "
        "The VCU rejects the invalid byte, raises the INVALID_SOC fault flag, and transitions to WARNING state."
    ),
    "REPEAT_COUNTER": (
        "The BMS rolling counter (Byte 6) freezes instead of incrementing modulo 256. "
        "The VCU detects stale freshness, registers C00103, and transitions to WARNING state."
    ),
    "UNKNOWN_ID": (
        "An unauthorized standard 11-bit CAN identifier appears on the bus. "
        "The VCU rejects the unrecognized frame, registers C00104, and flags WARNING state."
    ),
    "FLOOD": (
        "High-rate CAN bursts violate minimum inter-arrival timing. "
        "The VCU detects abnormal message frequency, registers C00105, and transitions to SIMULATED_SAFE_STATE."
    ),
    "STALE_SEQUENCE": (
        "Identical frozen 8-byte payloads repeat across consecutive frames. "
        "The VCU detects the stale sequence, registers C00106, and raises WARNING state."
    ),
    "RECOVERY": (
        "First triggers a BMS communication timeout into SIMULATED_SAFE_STATE (C00101), "
        "then restores clean periodic 0x180 frames to verify the VCU resolves the fault and returns to NORMAL."
    ),
}

PRECONDITIONS_MAP: Dict[str, str] = {
    "NORMAL": "Active transport (Simulation or Verified HW), 500 kbps CAN 2.0 loop running.",
    "TIMEOUT": "Verified NORMAL baseline, periodic 0x180 active, 0 active DTCs.",
    "INVALID_VOLTAGE": "Verified NORMAL baseline, valid last accepted voltage stored in VCU.",
    "INVALID_SOC": "Verified NORMAL baseline, nominal SOC (0–100%) active.",
    "REPEAT_COUNTER": "Verified NORMAL baseline, rolling counter incrementing normally.",
    "UNKNOWN_ID": "Verified NORMAL baseline, only known IDs (0x180/0x181) active.",
    "FLOOD": "Verified NORMAL baseline, nominal 100 ms BMS message period.",
    "STALE_SEQUENCE": "Verified NORMAL baseline, live updating BMS telemetry.",
    "RECOVERY": "Verified NORMAL baseline prior to injecting and clearing timeout.",
}


def _now_str() -> str:
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


def _append_log(stage: str, message: str, status: str = "INFO") -> None:
    if "guided_logs" not in st.session_state:
        st.session_state.guided_logs = []
    st.session_state.guided_logs.append(
        {
            "Time": _now_str(),
            "Stage": stage,
            "Status": status,
            "Details": message,
        }
    )


def _reset_downstream(reason: Optional[str] = None) -> None:
    """Reset baseline, execution, and save states whenever mode or connection changes."""
    st.session_state.guided_baseline_ok = False
    st.session_state.guided_baseline_ts = None
    st.session_state.guided_trace = None
    st.session_state.guided_saved_id = None
    if reason:
        _append_log("RESET", reason, "INFO")


def _render_stepper(steps: List[Tuple[int, str, str]]) -> None:
    """Render 7-step visual state-machine bar (DONE / CURRENT / LOCKED)."""
    cols = st.columns(7, gap="small")
    for col, (num, title, state) in zip(cols, steps):
        if state == "DONE":
            bg, bd, fg, badge = "rgba(34,197,139,0.16)", "#22C58B", "#22C58B", "&#10004;"
        elif state == "CURRENT":
            bg, bd, fg, badge = "rgba(37,99,235,0.22)", "#31C8D2", "#F2F6FC", "&#9654;"
        else:
            bg, bd, fg, badge = "#0B1628", "#1E3658", "#64748B", "&#9675;"

        col.markdown(
            f"""
            <div style="background:{bg};border:1px solid {bd};border-radius:8px;
                        padding:8px 6px;text-align:center;font-family:monospace;">
                <div style="font-size:0.70rem;color:{fg};font-weight:700;">{badge} STEP {num}</div>
                <div style="font-size:0.73rem;color:{'#F2F6FC' if state != 'LOCKED' else '#64748B'};
                            margin-top:2px;font-weight:600;">{title}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render PAGE 09 — Guided ECU Testing Workflow."""
    st.markdown(
        '<div style="font-size:0.74rem;color:#8592A6;margin-bottom:2px;">'
        'ECU-in-the-Loop Validation Workstation / <span style="color:#A7B5C8;">Guided ECU Testing</span></div>'
        '<div style="font-size:1.35rem;font-weight:700;color:#F2F6FC;margin-bottom:8px;">09. Guided ECU Testing</div>',
        unsafe_allow_html=True,
    )

    with st.expander("ℹ What is Guided ECU Testing & why is it important?", expanded=False):
        st.markdown(
            "- **Purpose:** Walks you step-by-step through a complete, repeatable EV ECU validation test—from verifying a clean `NORMAL` baseline to injecting a fault, inspecting the STM32 VCU's response, and saving auditable evidence to SQLite.\n"
            "- **Why it matters:** Prevents invalid tests by locking fault execution until connection and baseline verification genuinely pass, while translating low-level CAN/DTC behavior into plain language for demos and reviews.\n"
            "- **Strict Honesty:** No step is ever marked complete just by clicking Next—each gate reflects real observed transport, baseline, VCU, and database state."
        )

    # Initialize wizard session state safely
    scenario_keys = list(SCENARIO_SPECS.keys())
    if "guided_scenario" not in st.session_state or st.session_state.guided_scenario not in SCENARIO_SPECS:
        st.session_state.guided_scenario = "TIMEOUT" if "TIMEOUT" in SCENARIO_SPECS else scenario_keys[0]
    if "guided_baseline_ok" not in st.session_state:
        st.session_state.guided_baseline_ok = False
    if "guided_baseline_ts" not in st.session_state:
        st.session_state.guided_baseline_ts = None
    if "guided_trace" not in st.session_state:
        st.session_state.guided_trace = None
    if "guided_saved_id" not in st.session_state:
        st.session_state.guided_saved_id = None
    if "guided_logs" not in st.session_state:
        st.session_state.guided_logs = []
    if "guided_last_mode" not in st.session_state:
        st.session_state.guided_last_mode = em.transport.mode

    # If operating mode changed externally (e.g. Page 01 or Page 04), invalidate stale baseline/trace
    if st.session_state.guided_last_mode != em.transport.mode:
        st.session_state.guided_last_mode = em.transport.mode
        _reset_downstream(f"Operating mode changed to {em.transport.mode}; baseline and test state reset.")

    is_hw = isinstance(em.transport, SerialTransport)
    connected = em.transport.is_connected()
    mode = em.transport.mode
    ports = discover_serial_ports()

    # If transport disconnected, baseline is no longer valid
    if not connected and st.session_state.guided_baseline_ok:
        st.session_state.guided_baseline_ok = False
        _append_log("CONNECT", "Transport disconnected; baseline verification invalidated.", "WARNING")

    trace: Optional[FaultTraceRecord] = st.session_state.guided_trace
    saved_id = st.session_state.guided_saved_id

    # =========================================================================
    # TRUE SEQUENTIAL 7-STEP STATE MACHINE (Zero Pre-Marked Future Steps)
    # =========================================================================
    s1_done = True  # Active operating mode is selected (SIMULATION or LIVE HARDWARE)
    s2_done = connected
    s3_done = s2_done and bool(st.session_state.guided_baseline_ok)
    s4_done = s3_done and (st.session_state.guided_scenario in SCENARIO_SPECS)
    s5_done = s4_done and (trace is not None)
    s6_done = s5_done and bool(trace.observed_vcu_state)
    s7_done = s6_done and (saved_id is not None)

    done_flags = [s1_done, s2_done, s3_done, s4_done, s5_done, s6_done, s7_done]
    step_names = [
        "Select Mode",
        "Connect",
        "Verify Baseline",
        "Select Fault",
        "Execute Test",
        "Inspect VCU",
        "Save Result",
    ]
    first_incomplete = next((i for i, d in enumerate(done_flags) if not d), 7)

    stepper_data: List[Tuple[int, str, str]] = []
    for idx, (name, is_done) in enumerate(zip(step_names, done_flags)):
        if is_done:
            st_state = "DONE"
        elif idx == first_incomplete:
            st_state = "CURRENT"
        else:
            st_state = "LOCKED"
        stepper_data.append((idx + 1, name, st_state))

    _render_stepper(stepper_data)
    st.markdown("<div style='height:10px'></div>", unsafe_allow_html=True)

    # =========================================================================
    # LIVE FEEDBACK KPI STRIP (BMS, VCU, Active DTC, Torque & Flags)
    # =========================================================================
    bms = em.latest_bms
    vcu = em.latest_vcu
    active_dtcs = em.dtc_manager.get_active_dtcs()

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_tile(
            "BMS Status (0x180)",
            bms.status.name if (connected and bms) else "OFFLINE",
            f"{bms.voltage_v:.1f} V | {bms.soc_pct}% | Cnt {bms.rolling_counter}" if (connected and bms) else "Awaiting 0x180",
            tone="cyan" if (connected and bms and bms.status.name == "NORMAL") else ("red" if (connected and bms) else "grey"),
        )
    with k2:
        vcu_name = vcu.state.name if (connected and vcu) else "NOT RESPONDING"
        vcu_tone = "green" if vcu_name == "NORMAL" else ("amber" if vcu_name == "WARNING" else ("red" if vcu_name == "SIMULATED_SAFE_STATE" else "grey"))
        render_kpi_tile(
            "VCU Status (0x181)",
            vcu_name,
            f"Accepted V: {vcu.last_accepted_voltage_v:.1f} V" if (connected and vcu) else "Awaiting 0x181",
            tone=vcu_tone,
        )
    with k3:
        dtc_val = ", ".join(d.code for d in active_dtcs) if active_dtcs else "None"
        render_kpi_tile(
            "Active DTC",
            dtc_val,
            f"{len(active_dtcs)} active | {mode}",
            tone="red" if active_dtcs else "green",
        )
    with k4:
        trq_val = f"{vcu.simulated_torque_pct}% | 0x{vcu.active_fault_flags:02X}" if (connected and vcu) else "— | —"
        render_kpi_tile(
            "Torque & Fault Flags",
            trq_val,
            f"Stage: {step_names[min(first_incomplete, 6)]}",
            tone="amber" if (connected and vcu and vcu.active_fault_flags) else ("blue" if (connected and vcu) else "grey"),
        )

    # =========================================================================
    # MAIN TWO-COLUMN WORKSPACE: WIZARD CONTROLS (LEFT) | EVIDENCE & LOG (RIGHT)
    # =========================================================================
    col_left, col_right = st.columns([1.02, 1.18], gap="medium")

    with col_left:
        # --- STEP 1 & 2: Mode & Connection ---
        st.markdown("#### Steps 1–3: Mode, Connection & Normal Baseline")
        m1, m2 = st.columns(2, gap="small")
        with m1:
            if st.button(
                "1. SIMULATION MODE" + (" ✓" if not is_hw else ""),
                type="primary" if not is_hw else "secondary",
                use_container_width=True,
                key="gt_mode_sim",
            ):
                if is_hw:
                    st.session_state.auto_stream = False
                    st.session_state["_sync_autopoll_widget"] = True
                    st.session_state.auto_detect = False
                    st.session_state.ov_autodetect = False
                    em.switch_transport(MockTransport(seed=42))
                    st.session_state.guided_last_mode = MODE_SIMULATION
                    _reset_downstream("Switched to SIMULATION MODE.")
                    st.rerun()
        with m2:
            if st.button(
                "1. LIVE HARDWARE" + (" ✓" if is_hw else ""),
                type="primary" if is_hw else "secondary",
                use_container_width=True,
                key="gt_mode_hw",
            ):
                if not is_hw:
                    st.session_state.auto_stream = False
                    st.session_state["_sync_autopoll_widget"] = True
                    st.session_state.auto_detect = True
                    st.session_state.ov_autodetect = True
                    preferred = select_preferred_serial_port(ports)
                    default_port = preferred.device if preferred else ""
                    em.switch_transport(SerialTransport(port=default_port))
                    st.session_state.guided_last_mode = em.transport.mode
                    _reset_downstream("Switched to LIVE HARDWARE MODE.")
                    st.rerun()

        c_btn, b_btn, r_btn = st.columns([1.0, 1.15, 0.75], gap="small")
        with c_btn:
            if not is_hw:
                if not connected:
                    if st.button("2. Connect Sim", type="primary", use_container_width=True, key="gt_conn_sim"):
                        st.session_state.auto_detect = False
                        st.session_state.ov_autodetect = False
                        if em.transport.connect():
                            st.session_state.run_id = repo.start_test_run(
                                data_source=MODE_SIMULATION,
                                notes="Guided ECU Testing session",
                            )
                            for _ in range(3):
                                batch = em.tick()
                                if batch.frames:
                                    repo.log_can_frames(batch.frames, run_id=st.session_state.run_id)
                            _append_log("CONNECT", "Simulation transport connected (500 kbps synthetic loop).", "OK")
                            st.rerun()
                else:
                    if st.button("2. Connected ✓", disabled=True, use_container_width=True, key="gt_conn_ok"):
                        pass
            else:
                if not connected:
                    if st.button("2. Setup HW →", type="primary", use_container_width=True, key="gt_goto_hw"):
                        st.session_state.selected_page = "04 — Hardware & Connection"
                        st.rerun()
                else:
                    if st.button("2. HW Open ✓", disabled=True, use_container_width=True, key="gt_hw_ok"):
                        pass

        with b_btn:
            if st.button(
                "3. Verify Baseline" + (" ✓" if s3_done else ""),
                type="primary" if (s2_done and not s3_done) else "secondary",
                use_container_width=True,
                disabled=not s2_done,
                key="gt_verify_base",
            ):
                em.set_fault_mode("NORMAL")
                for _ in range(4):
                    batch = em.tick()
                    if batch.frames:
                        repo.log_can_frames(batch.frames, run_id=st.session_state.get("run_id"))

                has_bms = em.latest_bms is not None
                has_vcu = em.latest_vcu is not None
                vcu_norm = has_vcu and em.latest_vcu.state == VCUState.NORMAL
                no_active_faults = len(em.dtc_manager.get_active_dtcs()) == 0

                if has_bms and vcu_norm and no_active_faults:
                    st.session_state.guided_baseline_ok = True
                    st.session_state.guided_baseline_ts = time.time()
                    st.session_state.guided_trace = None
                    st.session_state.guided_saved_id = None
                    _append_log(
                        "BASELINE",
                        f"Verified NORMAL baseline ({mode}): BMS={em.latest_bms.voltage_v:.1f}V, VCU=NORMAL, 0 active DTCs.",
                        "PASS",
                    )
                else:
                    st.session_state.guided_baseline_ok = False
                    _append_log(
                        "BASELINE",
                        f"Baseline check failed: BMS={'OK' if has_bms else 'MISSING'}, "
                        f"VCU={em.latest_vcu.state.name if has_vcu else 'NO_RX'}, "
                        f"Active DTCs={len(em.dtc_manager.get_active_dtcs())}.",
                        "FAIL",
                    )
                st.rerun()

        with r_btn:
            if st.button("Reset", use_container_width=True, key="gt_reset"):
                _reset_downstream("Wizard reset by operator.")
                st.rerun()

        if is_hw and not connected:
            st.warning(
                "Live Hardware Mode is disconnected. Open **04 Hardware & Link** to verify your physical ESP32 + STM32 connection, "
                "or click **1. SIMULATION MODE** above."
            )
        elif not s3_done and s2_done:
            st.info("Click **3. Verify Baseline** to confirm nominal `0x180`/`0x181` exchange before fault execution unlocks.")

        # --- STEP 4 & 5: Scenario Selection & Execution ---
        st.markdown("#### Steps 4–5: Select Fault Scenario & Execute")
        chosen_key = st.selectbox(
            "Step 4 — Choose ECU Validation Scenario",
            options=scenario_keys,
            index=scenario_keys.index(st.session_state.guided_scenario),
            format_func=lambda k: f"{SCENARIO_SPECS[k].title} ({k})",
            disabled=not s3_done,
            key="gt_scen_select",
        )
        if chosen_key != st.session_state.guided_scenario:
            st.session_state.guided_scenario = chosen_key
            st.session_state.guided_trace = None
            st.session_state.guided_saved_id = None
            _append_log("SCENARIO", f"Selected scenario: {chosen_key}", "INFO")

        spec = SCENARIO_SPECS[st.session_state.guided_scenario]
        exp_state = spec.expected_vcu_state.name if hasattr(spec.expected_vcu_state, "name") else str(spec.expected_vcu_state)
        exp_dtc = spec.expected_dtc or "None (Flag / Nominal)"
        req_hw = (
            "None required (Local Deterministic Simulator)"
            if not is_hw
            else "ESP32-D0WD-V3 + 2x SN65HVD230 (120 Ω) + STM32F103 VCU"
        )

        spec_rows = [
            ("Test Purpose", spec.description, "#F2F6FC"),
            ("Preconditions", PRECONDITIONS_MAP.get(spec.key, "Verified NORMAL baseline."), "#A7B5C8"),
            ("Required Hardware", req_hw, "#31C8D2"),
            ("Expected VCU State", exp_state, "#F4B740"),
            ("Expected DTC", exp_dtc, "#FCA5A5" if spec.expected_dtc else "#22C58B"),
        ]
        render_kv_card(f"Scenario Briefing — {spec.title}", spec_rows, badge_text=spec.key, badge_color="#2563EB")

        st.markdown(
            f"""
            <div style="background:#13243B;border:1px solid #1E3658;border-left:3px solid #31C8D2;
                        border-radius:7px;padding:10px 13px;margin-bottom:10px;font-size:0.81rem;color:#CBD5E1;">
                <b style="color:#31C8D2;">Plain-Language Explanation:</b><br/>
                {PLAIN_EXPLANATIONS.get(spec.key, spec.description)}
            </div>
            """,
            unsafe_allow_html=True,
        )

        # Execution strictly gated on s3_done (Verified Baseline)
        if st.button(
            "▶ Step 5: Execute Guided ECU Test",
            type="primary",
            use_container_width=True,
            disabled=not s3_done,
            key="gt_btn_exec",
        ):
            engine = ECUValidationEngine(em)
            run_trace = engine.run_scenario(spec.key)
            for dtc in em.dtc_manager.get_all_dtcs():
                repo.upsert_dtc(dtc, run_id=st.session_state.get("run_id"))

            st.session_state.guided_trace = run_trace
            st.session_state.guided_saved_id = None
            _append_log(
                "EXECUTE",
                f"Executed {run_trace.scenario_name} ({run_trace.trace_id}): "
                f"Verdict={'PASS' if run_trace.passed else 'FAIL'}, "
                f"VCU={run_trace.observed_vcu_state}, DTC={','.join(run_trace.observed_dtcs) or 'None'}.",
                "PASS" if run_trace.passed else "FAIL",
            )
            st.rerun()

    # =========================================================================
    # RIGHT COLUMN: STEP 6 INSPECT VCU (EXPECTED VS ACTUAL) + STEP 7 SAVE + LOG
    # =========================================================================
    with col_right:
        st.markdown("#### Steps 6–7: Inspect VCU Response & Save Report")

        if trace is None:
            st.info(
                "**Waiting for Step 5 Execution.**\n\n"
                "Complete **Steps 1–3** on the left to verify a clean `NORMAL` baseline, "
                "pick a fault scenario in **Step 4**, and click **▶ Step 5: Execute Guided ECU Test** "
                "to compare expected vs. observed STM32 VCU evidence here."
            )
        else:
            # Final Verdict Banner
            if trace.passed:
                st.success(f"**PASS — Verified ECU Evidence ({trace.trace_id})** | {trace.verdict_reason}")
            else:
                st.error(f"**FAIL — Verification Mismatch ({trace.trace_id})** | {trace.verdict_reason}")

            # Expected vs. Actual Comparison Table
            exp_dtc_str = trace.expected_dtc or "None"
            obs_dtc_str = ", ".join(trace.observed_dtcs) if trace.observed_dtcs else "None"
            dtc_match = (
                (trace.expected_dtc in trace.observed_dtcs)
                if trace.expected_dtc
                else (len(trace.observed_dtcs) == 0)
            )
            state_match = trace.expected_vcu_state == trace.observed_vcu_state
            obs_torque = f"{em.latest_vcu.simulated_torque_pct} %" if em.latest_vcu else "N/A"
            lat_str = f"{trace.detection_latency_ms:.2f} ms" if trace.detection_latency_ms is not None else "N/A"
            rec_str = f"{trace.recovery_time_ms:.2f} ms" if trace.recovery_time_ms is not None else "N/A"

            cmp_df = pd.DataFrame(
                [
                    {
                        "Validation Check": "VCU Operating State",
                        "Expected": trace.expected_vcu_state,
                        "Actual Observed": trace.observed_vcu_state,
                        "Match": "✓ MATCH" if state_match else "✗ MISMATCH",
                    },
                    {
                        "Validation Check": "Registered DTC(s)",
                        "Expected": exp_dtc_str,
                        "Actual Observed": obs_dtc_str,
                        "Match": "✓ MATCH" if dtc_match else "✗ MISMATCH",
                    },
                    {
                        "Validation Check": "Active Fault Flags",
                        "Expected": "0x00 (Nominal)" if trace.scenario_name in ("NORMAL", "RECOVERY") else "Non-Zero Flag",
                        "Actual Observed": f"0x{trace.observed_fault_flags:02X}",
                        "Match": "✓ OK" if ((trace.observed_fault_flags == 0) == (trace.scenario_name in ("NORMAL", "RECOVERY"))) else "CHECK",
                    },
                    {
                        "Validation Check": "Simulated Torque / Latency",
                        "Expected": "Safe cutoff / measured",
                        "Actual Observed": f"Torque={obs_torque} | Det={lat_str} | Rec={rec_str}",
                        "Match": trace.data_source,
                    },
                ]
            )
            st.dataframe(cmp_df, use_container_width=True, hide_index=True, height=178)

            # Step 7: Save Result to SQLite Report
            s_col1, s_col2 = st.columns([1.45, 0.95], gap="small")
            with s_col1:
                if st.button(
                    "Step 7: Save Result to Report (SQLite)" + (" ✓" if s7_done else ""),
                    type="primary",
                    use_container_width=True,
                    disabled=s7_done,
                    key="gt_btn_save",
                ):
                    rec_id = repo.save_test_result(
                        scenario_name=trace.scenario_name,
                        passed=trace.passed,
                        expected_dtc=trace.expected_dtc,
                        observed_dtcs=trace.observed_dtcs,
                        expected_vcu_state=trace.expected_vcu_state,
                        observed_vcu_state=trace.observed_vcu_state,
                        detection_latency_ms=trace.detection_latency_ms,
                        recovery_time_ms=trace.recovery_time_ms,
                        notes=f"[Guided {trace.trace_id}] {trace.verdict_reason}",
                        data_source=trace.data_source,
                        run_id=st.session_state.get("run_id"),
                    )
                    st.session_state.guided_saved_id = rec_id if rec_id is not None else "SAVED"
                    _append_log(
                        "SAVE",
                        f"Saved {trace.scenario_name} ({trace.trace_id}) to SQLite report (record={st.session_state.guided_saved_id}).",
                        "OK",
                    )
                    st.rerun()
            with s_col2:
                if st.button("Open 10. Test Reports →", use_container_width=True, disabled=not s7_done, key="gt_open_rep"):
                    st.session_state.selected_page = "10 — Test Reports"
                    st.rerun()

            if s7_done:
                st.success(f"Validation result persisted to SQLite (Record `{saved_id}`). Open **10 Test Reports** to view or export.")

        # Full Guided Test Execution Log
        st.markdown("#### Full Guided Test Log")
        logs = st.session_state.guided_logs
        if logs:
            log_df = pd.DataFrame(reversed(logs))
            st.dataframe(log_df, use_container_width=True, hide_index=True, height=205)
            st.download_button(
                "⬇ Export Guided Test Log (CSV)",
                data=log_df.to_csv(index=False).encode("utf-8"),
                file_name=f"autocore_guided_log_{datetime.now().strftime('%H%M%S')}.csv",
                mime="text/csv",
                key="gt_exp_log",
            )
        else:
            st.caption("No guided test events logged yet. Complete Steps 2–3 to begin logging.")