"""Page 4 — Fault Injection & ECU Validation (Showcase-4 Layout)."""

import pandas as pd
import streamlit as st

from core.event_manager import EventManager
from core.traceability import FaultTraceRecord
from core.ui_theme import render_kv_card
from core.validation import ECUValidationEngine, SCENARIO_SPECS
from database.repositories import AutoCoreRepository


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render Page 4: Fault Injection & Verified ECU Validation."""
    st.markdown("### Fault Injection & ECU Validation")

    if "last_validation_trace" not in st.session_state:
        st.session_state.last_validation_trace = None

    connected = em.transport.is_connected()
    scenario_keys = list(SCENARIO_SPECS.keys())
    scenario_labels = [SCENARIO_SPECS[k].title for k in scenario_keys]

    col_left, col_right = st.columns([1.15, 1.85], gap="medium")

    # --- Left Panel: Fault Scenarios & Specification ---
    with col_left:
        st.markdown("#### Fault Scenarios")
        selected_idx = st.radio(
            "Select ECU Validation Scenario",
            options=list(range(len(scenario_keys))),
            format_func=lambda i: scenario_labels[i],
            label_visibility="collapsed",
        )
        spec = SCENARIO_SPECS[scenario_keys[selected_idx]]

        spec_rows = [
            ("Scenario Key", spec.key, "#38BDF8"),
            ("Injector ECU", spec.injector_device, "#F1F5F9"),
            ("Expected VCU State", spec.expected_vcu_state.name, "#FBBF24"),
            ("Expected DTC", spec.expected_dtc or "None (Flag / Nominal)", "#F87171" if spec.expected_dtc else "#34D399"),
            ("Expected Fault Flag", f"0x{int(spec.expected_fault_flag):02X}", "#93A8C7"),
        ]
        render_kv_card(
            title="Scenario Specification",
            rows=spec_rows,
            badge_text=em.transport.mode,
            badge_color="#10B981",
        )
        st.caption(f"**What it does:** {spec.description}")
        st.caption(f"**Simulates:** {spec.simulates}")

        if not connected:
            st.warning("Connect the transport in the sidebar before running validation.")

        if st.button(
            "Inject Fault & Verify ECU Response",
            type="primary",
            use_container_width=True,
            disabled=not connected,
        ):
            engine = ECUValidationEngine(em)
            trace = engine.run_scenario(spec.key)
            st.session_state.last_validation_trace = trace

            # Persist test result and updated DTCs into SQLite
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
            )
            for dtc in em.dtc_manager.get_all_dtcs():
                repo.upsert_dtc(dtc, run_id=run_id)
            st.rerun()

    # --- Right Panel: Observed ECU Response & Fault-to-Response Trace ---
    with col_right:
        st.markdown("#### Validation Evidence & Result")
        trace: FaultTraceRecord | None = st.session_state.last_validation_trace

        if trace is None:
            st.info(
                "Select one of the 9 scenarios on the left and click "
                "**Inject Fault & Verify ECU Response**. A **PASS** verdict is only "
                "awarded when the expected VCU state, fault flag, and DTC are actually observed."
            )
            return

        # Showcase-4 PASS / FAIL Banner
        if trace.passed:
            st.markdown(
                f"""
                <div style="background:linear-gradient(180deg,#0D332B 0%,#0A2220 100%);
                            border:1px solid #10B981;border-radius:10px;padding:16px;
                            text-align:center;margin-bottom:12px;">
                    <div style="font-size:1.5rem;font-weight:800;color:#34D399;">PASS — {trace.scenario_name}</div>
                    <div style="font-size:0.88rem;color:#D1FAE5;margin-top:4px;">{trace.verdict_reason}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                f"""
                <div style="background:linear-gradient(180deg,#3F121D 0%,#220D14 100%);
                            border:1px solid #EF4444;border-radius:10px;padding:16px;
                            text-align:center;margin-bottom:12px;">
                    <div style="font-size:1.5rem;font-weight:800;color:#F87171;">FAIL — {trace.scenario_name}</div>
                    <div style="font-size:0.88rem;color:#FEE2E2;margin-top:4px;">{trace.verdict_reason}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        det_str = (
            f"{trace.detection_latency_ms:.2f} ms"
            if trace.detection_latency_ms is not None
            else "N/A (Nominal)"
        )
        rec_str = (
            f"{trace.recovery_time_ms:.2f} ms"
            if trace.recovery_time_ms is not None
            else "N/A"
        )
        obs_dtc_str = ", ".join(trace.observed_dtcs) if trace.observed_dtcs else "None"

        evidence_rows = [
            ("Trace ID", trace.trace_id, "#38BDF8"),
            ("Data Source / Clock", f"{trace.data_source} ({trace.timing_clock_source})", "#93A8C7"),
            ("Expected VCU State", trace.expected_vcu_state, "#F1F5F9"),
            ("Observed VCU State", trace.observed_vcu_state, "#34D399" if trace.passed else "#F87171"),
            ("Expected DTC", trace.expected_dtc or "None", "#F1F5F9"),
            ("Observed DTC(s)", obs_dtc_str, "#FBBF24" if trace.observed_dtcs else "#34D399"),
            ("Observed Fault Flags", f"0x{trace.observed_fault_flags:02X}", "#38BDF8"),
            ("Observed Detection Latency", det_str, "#38BDF8"),
            ("Observed Recovery Time", rec_str, "#34D399"),
        ]
        render_kv_card(
            title="Observed ECU Response Breakdown",
            rows=evidence_rows,
            badge_text="VERIFIED EVIDENCE",
            badge_color="#34D399" if trace.passed else "#F87171",
        )

        # Fault-to-Response Lifecycle Trace (Improvement 4)
        with st.expander("Fault-to-Response Lifecycle Trace & Captured Frames", expanded=True):
            ev_df = pd.DataFrame(
                [
                    {
                        "Stage": e.stage,
                        "Monotonic (s)": round(e.monotonic_s, 4),
                        "Detail": e.detail,
                    }
                    for e in trace.events
                ]
            )
            st.dataframe(ev_df, use_container_width=True, hide_index=True, height=180)
            st.download_button(
                label="Download Evidence Trace (JSON)",
                data=trace.to_json(),
                file_name=f"{trace.trace_id}_{trace.scenario_name}.json",
                mime="application/json",
            )