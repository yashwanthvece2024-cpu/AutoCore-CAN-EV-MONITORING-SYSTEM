"""Page 10 — Test Results & Performance Reports for AutoCore-CAN EV."""

from datetime import datetime
import json
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from communication.serial_transport import SerialTransport
from config.can_protocol import CAN_ID_BMS_STATUS
from core.event_manager import EventManager
from core.ui_theme import apply_dark_plotly_layout, render_kpi_tile, render_kv_card
from database.repositories import AutoCoreRepository


def _build_printable_html(df: pd.DataFrame, source_filter: str) -> str:
    table_html = df.to_html(index=False, border=0)
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>AutoCore-CAN EV Validation Report</title>
<style>
body {{ font-family: Arial, sans-serif; background:#08101E; color:#E6EDF7; padding:24px; }}
h1 {{ color:#38BDF8; }}
table {{ border-collapse:collapse; width:100%; margin-top:16px; font-size:13px; }}
th, td {{ border:1px solid #1E3A5F; padding:8px; text-align:left; }}
th {{ background:#10213D; color:#7DD3FC; }}
</style></head><body>
<h1>AutoCore-CAN EV — ECU Validation Report</h1>
<p>Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Filter: {source_filter} | Total Records: {len(df)}</p>
<p><em>Notice: All records are explicitly tagged SIMULATION or HARDWARE. Simulated figures are not physical bench measurements.</em></p>
{table_html}
</body></html>"""


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render Page 10: Test Results & Performance Reports."""
    st.markdown("### 10. Test Results & Performance Reports")

    all_results = repo.get_test_results(limit=200)
    f_col, _ = st.columns([1.2, 2.8])
    with f_col:
        source_filter = st.radio(
            "Data Source Filter",
            options=["ALL", "SIMULATION", "HARDWARE"],
            horizontal=True,
        )

    filtered = [
        r for r in all_results
        if source_filter == "ALL" or str(r.get("data_source", "")).upper() == source_filter
    ]

    total_runs = len(filtered)
    passed_runs = sum(1 for r in filtered if r.get("passed"))
    failed_runs = total_runs - passed_runs
    latencies = [float(r["detection_latency_ms"]) for r in filtered if r.get("detection_latency_ms") is not None]
    recoveries = [float(r["recovery_time_ms"]) for r in filtered if r.get("recovery_time_ms") is not None]

    avg_lat = f"{np.mean(latencies):.1f} ms" if latencies else "N/A"
    avg_rec = f"{np.mean(recoveries):.1f} ms" if recoveries else "N/A"
    pass_rate = f"{(passed_runs / total_runs * 100.0):.1f}%" if total_runs else "0.0%"
    tag = f"[{source_filter}]"

    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        render_kpi_tile("Total Runs", str(total_runs), tag, tone="blue")
    with k2:
        render_kpi_tile("Passed", f"{passed_runs} ({pass_rate})", "Verified evidence", tone="green")
    with k3:
        render_kpi_tile("Failed", str(failed_runs), "Honest mismatches", tone="red" if failed_runs else "grey")
    with k4:
        render_kpi_tile("Avg Detection Latency", avg_lat, tag, tone="amber")
    with k5:
        render_kpi_tile("Avg Recovery Time", avg_rec, tag, tone="indigo")

    c_chart1, c_chart2, c_meta = st.columns([1.3, 1.0, 0.9], gap="medium")

    with c_chart1:
        st.markdown("#### Detection & Recovery Latency by Scenario (ms)")
        if filtered:
            recent = list(reversed(filtered[:15]))
            fig_lat = go.Figure()
            fig_lat.add_trace(
                go.Bar(
                    name="Detection (ms)",
                    x=[f"{r['scenario_name']} #{r['id']}" for r in recent],
                    y=[r["detection_latency_ms"] or 0.0 for r in recent],
                    marker_color="#38BDF8",
                )
            )
            fig_lat.add_trace(
                go.Bar(
                    name="Recovery (ms)",
                    x=[f"{r['scenario_name']} #{r['id']}" for r in recent],
                    y=[r["recovery_time_ms"] or 0.0 for r in recent],
                    marker_color="#F59E0B",
                )
            )
            fig_lat.update_layout(barmode="group")
            apply_dark_plotly_layout(fig_lat, height=240, y_title="ms")
            st.plotly_chart(fig_lat, use_container_width=True, key="report_latency_bar")
        else:
            st.info("Run scenarios on Page 05 or Page 09 to populate latency charts.")

    with c_chart2:
        st.markdown("#### 0x180 Message Period & Jitter")
        bms_ts = [f.timestamp for f in em.can_frames if f.arbitration_id == CAN_ID_BMS_STATUS]
        if len(bms_ts) >= 3:
            periods_ms = np.diff(bms_ts) * 1000.0
            periods_ms = periods_ms[(periods_ms > 0) & (periods_ms < 2000)]
            if len(periods_ms) > 0:
                fig_jit = go.Figure(
                    data=[go.Histogram(x=periods_ms, marker_color="#10B981", nbinsx=15)]
                )
                apply_dark_plotly_layout(fig_jit, height=240, y_title="Count")
                st.plotly_chart(fig_jit, use_container_width=True, key="report_period_hist")
                st.caption(
                    f"Host-observed 0x180 Mean Period: **{np.mean(periods_ms):.1f} ms** | "
                    f"Jitter (Std): **{np.std(periods_ms):.2f} ms** ({len(periods_ms)} samples, {em.transport.mode})"
                )
            else:
                st.info("Insufficient 0x180 period intervals yet.")
        else:
            st.info("Stream `0x180` frames to measure message period and jitter.")

    with c_meta:
        st.markdown("#### Measured vs. Unavailable Metrics")
        is_hw = isinstance(em.transport, SerialTransport)
        rows = [
            ("CAN TEC / REC", f"{em.transport.can_tec} / {em.transport.can_rec}" if (is_hw and em.transport.can_tec is not None) else "UNAVAILABLE", "#94A3B8"),
            ("RX FIFO Overruns", str(em.transport.can_fifo_overruns) if (is_hw and em.transport.can_fifo_overruns is not None) else "UNAVAILABLE", "#94A3B8"),
            ("STM32 Local Clock", "UNAVAILABLE (Needs HW)" if not is_hw else "Awaiting Firmware", "#94A3B8"),
            ("ML Inference Latency", "UNAVAILABLE (Model Not Trained)", "#94A3B8"),
            ("SQLite Persistence", "ACTIVE (Measured)", "#34D399"),
        ]
        render_kv_card("Honest Metric Availability", rows, badge_text=em.transport.mode, badge_color="#F59E0B" if not is_hw else "#38BDF8")

    st.markdown("#### Validation Test History (SQLite)")
    if filtered:
        df = pd.DataFrame(
            [
                {
                    "ID": r["id"],
                    "Timestamp": datetime.fromtimestamp(r["timestamp"]).strftime("%Y-%m-%d %H:%M:%S"),
                    "Scenario": r["scenario_name"],
                    "Verdict": "PASS" if r["passed"] else "FAIL",
                    "Expected DTC": r["expected_dtc"] or "None",
                    "Observed DTC": r["observed_dtcs"] or "None",
                    "Expected State": r["expected_vcu_state"],
                    "Observed State": r["observed_vcu_state"],
                    "Detection (ms)": r["detection_latency_ms"] if r["detection_latency_ms"] is not None else "—",
                    "Recovery (ms)": r["recovery_time_ms"] if r["recovery_time_ms"] is not None else "—",
                    "Data Source": r["data_source"],
                    "Notes": r["notes"],
                }
                for r in filtered
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True, height=280)

        e1, e2, e3 = st.columns(3)
        with e1:
            st.download_button(
                "Export CSV Report",
                data=df.to_csv(index=False).encode("utf-8"),
                file_name="autocore_validation_report.csv",
                mime="text/csv",
                use_container_width=True,
            )
        with e2:
            st.download_button(
                "Export JSON Evidence",
                data=json.dumps(filtered, indent=2).encode("utf-8"),
                file_name="autocore_validation_report.json",
                mime="application/json",
                use_container_width=True,
            )
        with e3:
            st.download_button(
                "Export Printable HTML Report",
                data=_build_printable_html(df, source_filter).encode("utf-8"),
                file_name="autocore_validation_report.html",
                mime="text/html",
                use_container_width=True,
            )
    else:
        st.info("No saved validation test records match this filter yet.")