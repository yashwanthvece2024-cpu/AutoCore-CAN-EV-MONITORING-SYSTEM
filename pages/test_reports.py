"""PAGE 10 — Test Reports & Validation Audit Center for AutoCore-CAN EV."""

from collections import defaultdict
from datetime import datetime
import html
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config.settings import PROJECT_NAME
from core.event_manager import EventManager
from core.ui_theme import apply_dark_plotly_layout, render_kpi_tile, render_kv_card
from database.repositories import AutoCoreRepository

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ML_METRICS_PATH = PROJECT_ROOT / "ml" / "models" / "evaluation_metrics.json"


def _fmt_ts(ts: Any) -> str:
    if ts is None or ts == "":
        return "—"
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    return str(ts)


def _fmt_time_short(ts: Any) -> str:
    if ts is None or ts == "":
        return "—"
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(float(ts)).strftime("%H:%M:%S")
    return str(ts)


def _extract_trace_id(notes: str) -> str:
    if not notes:
        return "—"
    match = re.search(r"(TRC-[A-Za-z0-9_-]+)", notes)
    return match.group(1) if match else "—"


def _normalize_dtcs(raw: Any) -> str:
    if raw is None or raw == "":
        return "None"
    if isinstance(raw, (list, tuple)):
        cleaned = [str(x).strip() for x in raw if str(x).strip()]
        return ", ".join(cleaned) if cleaned else "None"
    txt = str(raw).strip()
    if txt in ("[]", "()", "None"):
        return "None"
    return txt


def _load_ml_metrics_optional() -> Optional[Dict[str, Any]]:
    if not ML_METRICS_PATH.exists():
        return None
    try:
        return json.loads(ML_METRICS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def _build_scenario_pass_fail_chart(records: List[Dict[str, Any]]) -> go.Figure:
    """Grouped bar chart of PASS vs FAIL counts per scenario."""
    counts: Dict[str, Dict[str, int]] = defaultdict(lambda: {"PASS": 0, "FAIL": 0})
    for r in records:
        scen = str(r.get("scenario_name", "UNKNOWN"))
        verdict = "PASS" if bool(r.get("passed")) else "FAIL"
        counts[scen][verdict] += 1

    scenarios = sorted(counts.keys())
    pass_vals = [counts[s]["PASS"] for s in scenarios]
    fail_vals = [counts[s]["FAIL"] for s in scenarios]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="PASS",
            x=scenarios,
            y=pass_vals,
            marker_color="#22C58B",
            text=pass_vals,
            textposition="auto",
        )
    )
    fig.add_trace(
        go.Bar(
            name="FAIL",
            x=scenarios,
            y=fail_vals,
            marker_color="#EF5350",
            text=fail_vals,
            textposition="auto",
        )
    )
    fig.update_layout(barmode="group")
    apply_dark_plotly_layout(fig, height=235, y_title="Test Runs")
    fig.update_xaxes(type="category", tickangle=-20)
    return fig


def _build_latency_trend_chart(records: List[Dict[str, Any]]) -> go.Figure:
    """Plot measured detection latency and recovery time across chronological runs."""
    ordered = list(reversed(records))
    x_det, y_det, txt_det = [], [], []
    x_rec, y_rec, txt_rec = [], [], []

    for idx, r in enumerate(ordered, start=1):
        label = f"#{idx} {r.get('scenario_name', '')}"
        det = r.get("detection_latency_ms")
        rec = r.get("recovery_time_ms")
        if det is not None:
            x_det.append(label)
            y_det.append(float(det))
            txt_det.append(f"{float(det):.1f} ms")
        if rec is not None:
            x_rec.append(label)
            y_rec.append(float(rec))
            txt_rec.append(f"{float(rec):.1f} ms")

    fig = go.Figure()
    if x_det:
        fig.add_trace(
            go.Scatter(
                x=x_det,
                y=y_det,
                mode="lines+markers",
                name="Detection Latency (ms)",
                line=dict(color="#31C8D2", width=2.2),
                marker=dict(size=7, color="#31C8D2"),
                text=txt_det,
            )
        )
    if x_rec:
        fig.add_trace(
            go.Scatter(
                x=x_rec,
                y=y_rec,
                mode="lines+markers",
                name="Recovery Time (ms)",
                line=dict(color="#F4B740", width=2.0, dash="dot"),
                marker=dict(size=7, color="#F4B740"),
                text=txt_rec,
            )
        )
    apply_dark_plotly_layout(fig, height=235, y_title="Milliseconds (ms)")
    fig.update_xaxes(type="category", tickangle=-20)
    return fig


def _generate_markdown_report(
    records: List[Dict[str, Any]],
    summary: Dict[str, Any],
    dtcs: list,
    ml_metrics: Optional[Dict[str, Any]],
) -> str:
    """Build a clean, auditable Markdown validation report."""
    lines = [
        f"# {PROJECT_NAME} — ECU Validation Test Report",
        "",
        f"- **Generated At:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **Filter Scope:** Source=`{summary['source_filter']}`, Verdict=`{summary['verdict_filter']}`, Scenario=`{summary['scenario_filter']}`",
        f"- **Total Tests:** {summary['total']} (PASS: {summary['passed']}, FAIL: {summary['failed']}, Pass Rate: {summary['pass_rate_txt']})",
        f"- **Data Source Breakdown:** Simulation={summary['sim_count']} | Hardware={summary['hw_count']}",
        f"- **Mean Detection Latency:** {summary['avg_det_txt']} | **Mean Recovery Time:** {summary['avg_rec_txt']}",
        "",
        "> **Disclosure:** Simulation results validate deterministic software/protocol behavior and are explicitly separated from physical ESP32/STM32 bench verification. DTCs `C00101`–`C00106` are project-defined (non-OEM).",
        "",
        "## Validation Results",
        "",
        "| Time | Source | Scenario | Verdict | Expected VCU | Observed VCU | Expected DTC | Observed DTCs | Det (ms) | Rec (ms) | Trace ID |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for r in records:
        det_s = f"{float(r['detection_latency_ms']):.2f}" if r.get("detection_latency_ms") is not None else "—"
        rec_s = f"{float(r['recovery_time_ms']):.2f}" if r.get("recovery_time_ms") is not None else "—"
        lines.append(
            f"| {_fmt_ts(r.get('timestamp'))} | {r.get('data_source', '—')} | {r.get('scenario_name', '—')} | "
            f"{'PASS' if r.get('passed') else 'FAIL'} | {r.get('expected_vcu_state', '—')} | {r.get('observed_vcu_state', '—')} | "
            f"{r.get('expected_dtc') or 'None'} | {_normalize_dtcs(r.get('observed_dtcs'))} | {det_s} | {rec_s} | "
            f"{_extract_trace_id(str(r.get('notes', '')))} |"
        )

    lines.extend(["", "## Session DTC Summary (Project-Defined, Non-OEM)", ""])
    if dtcs:
        lines.append("| Code | Description | Severity | State | Count | Last Seen |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        for d in dtcs:
            lines.append(
                f"| {d.code} | {getattr(d, 'name', '')} | {getattr(d, 'severity', '')} | "
                f"{'ACTIVE' if d.active else 'RESOLVED'} | {getattr(d, 'occurrence_count', 1)} | {_fmt_ts(getattr(d, 'last_seen', None))} |"
            )
    else:
        lines.append("No DTCs recorded in the current live session.")

    if ml_metrics:
        lines.extend(
            [
                "",
                "## Passive ML Anomaly Model Summary (Advisory Only)",
                "",
                f"- **Model:** {ml_metrics.get('model_type', 'RandomForestClassifier')}",
                f"- **Dataset Source:** {ml_metrics.get('dataset_source', 'Unknown')}",
                f"- **Split Strategy:** {ml_metrics.get('split_strategy', 'Session-Separated')}",
                f"- **Precision / Recall / Macro F1:** {ml_metrics.get('precision', 'N/A')} / {ml_metrics.get('recall', 'N/A')} / {ml_metrics.get('macro_f1', 'N/A')}",
                f"- **Normal False-Positive Rate:** {ml_metrics.get('false_positive_rate', 'N/A')}",
            ]
        )

    return "\n".join(lines) + "\n"


def _generate_html_report(
    records: List[Dict[str, Any]],
    summary: Dict[str, Any],
    dtcs: list,
    ml_metrics: Optional[Dict[str, Any]],
) -> str:
    """Build a self-contained, print-ready HTML engineering report (Ctrl+P -> Save as PDF)."""
    rows_html = "".join(
        f"""
        <tr>
            <td>{html.escape(_fmt_ts(r.get('timestamp')))}</td>
            <td><span class="pill {'pill-hw' if str(r.get('data_source')).upper() == 'HARDWARE' else 'pill-sim'}">{html.escape(str(r.get('data_source', '—')))}</span></td>
            <td><b>{html.escape(str(r.get('scenario_name', '—')))}</b></td>
            <td><span class="pill {'pill-pass' if r.get('passed') else 'pill-fail'}">{'PASS' if r.get('passed') else 'FAIL'}</span></td>
            <td>{html.escape(str(r.get('expected_vcu_state', '—')))}</td>
            <td>{html.escape(str(r.get('observed_vcu_state', '—')))}</td>
            <td>{html.escape(str(r.get('expected_dtc') or 'None'))}</td>
            <td>{html.escape(_normalize_dtcs(r.get('observed_dtcs')))}</td>
            <td>{f"{float(r['detection_latency_ms']):.2f} ms" if r.get('detection_latency_ms') is not None else '—'}</td>
            <td>{f"{float(r['recovery_time_ms']):.2f} ms" if r.get('recovery_time_ms') is not None else '—'}</td>
            <td><code>{html.escape(_extract_trace_id(str(r.get('notes', ''))))}</code></td>
        </tr>
        """
        for r in records
    )

    dtc_rows_html = "".join(
        f"""
        <tr>
            <td><code>{html.escape(str(d.code))}</code></td>
            <td>{html.escape(str(getattr(d, 'name', '')))}</td>
            <td>{html.escape(str(getattr(d, 'severity', '')))}</td>
            <td><span class="pill {'pill-fail' if d.active else 'pill-pass'}">{'ACTIVE' if d.active else 'RESOLVED'}</span></td>
            <td>{int(getattr(d, 'occurrence_count', 1))}</td>
            <td>{html.escape(_fmt_ts(getattr(d, 'last_seen', None)))}</td>
        </tr>
        """
        for d in dtcs
    )

    ml_section = ""
    if ml_metrics:
        ml_section = f"""
        <h2>Passive ML Anomaly Analysis Summary (Advisory Only)</h2>
        <div class="meta-box">
            <b>Model:</b> {html.escape(str(ml_metrics.get('model_type', 'RandomForest')))} &nbsp;|&nbsp;
            <b>Dataset:</b> {html.escape(str(ml_metrics.get('dataset_source', 'Unknown')))} &nbsp;|&nbsp;
            <b>Split:</b> {html.escape(str(ml_metrics.get('split_strategy', 'Session-Separated')))}<br/>
            <b>Precision:</b> {ml_metrics.get('precision', 'N/A')} &nbsp;|&nbsp;
            <b>Recall:</b> {ml_metrics.get('recall', 'N/A')} &nbsp;|&nbsp;
            <b>Macro F1:</b> {ml_metrics.get('macro_f1', 'N/A')} &nbsp;|&nbsp;
            <b>Normal FPR:</b> {ml_metrics.get('false_positive_rate', 'N/A')}
        </div>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>{html.escape(PROJECT_NAME)} — ECU Validation Report</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #0F172A; margin: 28px; background: #FFFFFF; }}
    h1 {{ font-size: 22px; margin-bottom: 4px; color: #0B1628; }}
    h2 {{ font-size: 15px; margin-top: 22px; margin-bottom: 8px; color: #1E3A5F; border-bottom: 1px solid #CBD5E1; padding-bottom: 4px; }}
    .sub {{ font-size: 12px; color: #475569; margin-bottom: 16px; }}
    .kpi-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 16px; }}
    .kpi {{ border: 1px solid #CBD5E1; border-top: 3px solid #2563EB; border-radius: 6px; padding: 10px 12px; background: #F8FAFC; }}
    .kpi-lbl {{ font-size: 10px; text-transform: uppercase; color: #64748B; font-weight: 700; }}
    .kpi-val {{ font-size: 18px; font-weight: 700; font-family: monospace; margin-top: 4px; color: #0F172A; }}
    .kpi-sub {{ font-size: 11px; color: #64748B; margin-top: 2px; }}
    .meta-box {{ background: #F8FAFC; border: 1px solid #CBD5E1; border-left: 4px solid #2563EB; padding: 10px 12px; font-size: 12px; line-height: 1.5; margin-bottom: 12px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; margin-top: 6px; }}
    th {{ background: #0E1B2F; color: #F8FAFC; text-align: left; padding: 7px 8px; }}
    td {{ padding: 6px 8px; border-bottom: 1px solid #E2E8F0; }}
    tr:nth-child(even) {{ background: #F8FAFC; }}
    .pill {{ display: inline-block; padding: 2px 7px; border-radius: 4px; font-family: monospace; font-size: 10.5px; font-weight: 700; }}
    .pill-pass {{ background: #DCFCE7; color: #166534; }}
    .pill-fail {{ background: #FEE2E2; color: #991B1B; }}
    .pill-sim  {{ background: #FEF3C7; color: #92400E; }}
    .pill-hw   {{ background: #E0F2FE; color: #075985; }}
    @media print {{ body {{ margin: 12px; }} }}
  </style>
</head>
<body>
  <h1>{html.escape(PROJECT_NAME)} &mdash; ECU-in-the-Loop Validation Report</h1>
  <div class="sub">Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} &nbsp;|&nbsp; Protocol: Classical CAN 2.0 (500 kbps) &nbsp;|&nbsp; Scope: Source={html.escape(summary['source_filter'])}, Verdict={html.escape(summary['verdict_filter'])}</div>

  <div class="meta-box">
    <b>Engineering Honesty Notice:</b> <code>SIMULATION</code> entries reflect deterministic software/protocol verification and are strictly separated from physical <code>HARDWARE</code> ESP32 + STM32 bench tests. Diagnostic codes <code>C00101</code>&ndash;<code>C00106</code> are project-defined (non-OEM).
  </div>

  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-lbl">Total Tests</div><div class="kpi-val">{summary['total']}</div><div class="kpi-sub">Sim: {summary['sim_count']} | HW: {summary['hw_count']}</div></div>
    <div class="kpi"><div class="kpi-lbl">Pass Rate</div><div class="kpi-val">{summary['pass_rate_txt']}</div><div class="kpi-sub">PASS: {summary['passed']} | FAIL: {summary['failed']}</div></div>
    <div class="kpi"><div class="kpi-lbl">Mean Detection Latency</div><div class="kpi-val">{summary['avg_det_txt']}</div><div class="kpi-sub">Measured test runs</div></div>
    <div class="kpi"><div class="kpi-lbl">Mean Recovery Time</div><div class="kpi-val">{summary['avg_rec_txt']}</div><div class="kpi-sub">Recovery scenarios</div></div>
  </div>

  <h2>Validation Test Results ({len(records)} Records)</h2>
  <table>
    <thead>
      <tr>
        <th>Timestamp</th><th>Source</th><th>Scenario</th><th>Verdict</th>
        <th>Expected VCU</th><th>Observed VCU</th><th>Expected DTC</th><th>Observed DTCs</th>
        <th>Det Latency</th><th>Recovery</th><th>Trace ID</th>
      </tr>
    </thead>
    <tbody>{rows_html or '<tr><td colspan="11">No test records in selected filter.</td></tr>'}</tbody>
  </table>

  <h2>Session DTC Registry ({len(dtcs)} Codes)</h2>
  <table>
    <thead>
      <tr><th>Code</th><th>Description</th><th>Severity</th><th>State</th><th>Count</th><th>Last Seen</th></tr>
    </thead>
    <tbody>{dtc_rows_html or '<tr><td colspan="6">No DTCs recorded in live session.</td></tr>'}</tbody>
  </table>

  {ml_section}
</body>
</html>
"""


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render PAGE 10 — Test Reports & Validation Audit Center."""
    st.markdown(
        '<div style="font-size:0.74rem;color:#8592A6;margin-bottom:2px;">'
        'ECU-in-the-Loop Validation Workstation / <span style="color:#A7B5C8;">Test Reports</span></div>'
        '<div style="font-size:1.35rem;font-weight:700;color:#F2F6FC;margin-bottom:8px;">10. Test Reports &amp; Validation Audit</div>',
        unsafe_allow_html=True,
    )

    with st.expander("ℹ What is Test Reports & why is it important?", expanded=False):
        st.markdown(
            "- **Purpose:** Consolidates every persisted ECU validation test from SQLite into an executive summary, pass/fail breakdown, latency trend, row-level evidence inspector, and exportable engineering reports.\n"
            "- **Why it matters:** Proves repeatability and traceability for project demos, academic reports, and engineering audits—while cleanly separating `SIMULATION` runs from physical `HARDWARE` runs.\n"
            "- **How to use:** Filter by Data Source, Verdict, or Scenario, click any row to inspect its full trace notes, or export **CSV**, **JSON**, **Markdown**, or a **Print-Ready HTML Report** (`Ctrl + P` → Save as PDF)."
        )

    st.markdown(
        """
        <div style="background:rgba(49,200,210,0.09);border:1px solid #31C8D2;border-left:4px solid #31C8D2;
                    border-radius:7px;padding:8px 14px;margin-bottom:12px;font-size:0.79rem;color:#CBD5E1;">
            <b>AUDIT INTEGRITY NOTICE:</b> All metrics below are computed strictly from persisted SQLite validation records.
            <code>SIMULATION</code> and <code>HARDWARE</code> results are explicitly tagged and filterable so synthetic tests are never confused with physical ECU sign-off.
        </div>
        """,
        unsafe_allow_html=True,
    )

    raw_results: List[Dict[str, Any]] = repo.get_test_results(limit=500)
    all_dtcs = em.dtc_manager.get_all_dtcs()
    ml_metrics = _load_ml_metrics_optional()

    if not raw_results:
        st.info(
            "No validation test results have been saved to SQLite yet. "
            "Run a scenario on **05 Fault Injection**, **09 Guided Testing**, or **01 System Overview (Run Baseline Test)** "
            "to populate this report."
        )
        return

    # =========================================================================
    # FILTER & SEARCH TOOLBAR
    # =========================================================================
    all_sources = sorted({str(r.get("data_source", "UNKNOWN")) for r in raw_results})
    all_scenarios = sorted({str(r.get("scenario_name", "UNKNOWN")) for r in raw_results})

    f1, f2, f3, f4 = st.columns([1.0, 0.9, 1.25, 1.55], gap="small")
    with f1:
        src_filter = st.selectbox("Data Source", options=["ALL"] + all_sources, index=0, key="rep_src_filter")
    with f2:
        verdict_filter = st.selectbox("Verdict", options=["ALL", "PASS", "FAIL"], index=0, key="rep_verdict_filter")
    with f3:
        scen_filter = st.selectbox("Scenario", options=["ALL"] + all_scenarios, index=0, key="rep_scen_filter")
    with f4:
        search_q = st.text_input(
            "Search Trace ID / DTC / Notes",
            placeholder="e.g. TRC-, C00102, INVALID_VOLTAGE...",
            key="rep_search_q",
        )

    q = search_q.strip().lower()
    filtered: List[Dict[str, Any]] = []
    for r in raw_results:
        src_val = str(r.get("data_source", "UNKNOWN"))
        ver_val = "PASS" if bool(r.get("passed")) else "FAIL"
        scn_val = str(r.get("scenario_name", "UNKNOWN"))

        if src_filter != "ALL" and src_val != src_filter:
            continue
        if verdict_filter != "ALL" and ver_val != verdict_filter:
            continue
        if scen_filter != "ALL" and scn_val != scen_filter:
            continue
        if q:
            hay = f"{scn_val} {ver_val} {src_val} {r.get('expected_dtc', '')} {r.get('observed_dtcs', '')} {r.get('notes', '')}".lower()
            if q not in hay:
                continue
        filtered.append(r)

    # =========================================================================
    # TOP 4 EXECUTIVE KPI TILES
    # =========================================================================
    total_cnt = len(filtered)
    pass_cnt = sum(1 for r in filtered if bool(r.get("passed")))
    fail_cnt = total_cnt - pass_cnt
    sim_cnt = sum(1 for r in filtered if str(r.get("data_source", "")).upper() == "SIMULATION")
    hw_cnt = sum(1 for r in filtered if str(r.get("data_source", "")).upper() == "HARDWARE")
    pass_rate_txt = f"{(pass_cnt / total_cnt) * 100.0:.1f}%" if total_cnt else "N/A"

    det_vals = [float(r["detection_latency_ms"]) for r in filtered if r.get("detection_latency_ms") is not None]
    rec_vals = [float(r["recovery_time_ms"]) for r in filtered if r.get("recovery_time_ms") is not None]
    avg_det_txt = f"{sum(det_vals) / len(det_vals):.2f} ms" if det_vals else "N/A"
    avg_rec_txt = f"{sum(rec_vals) / len(rec_vals):.2f} ms" if rec_vals else "N/A"

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_tile("Validation Tests", str(total_cnt), f"Sim: {sim_cnt} | Hardware: {hw_cnt}", tone="blue")
    with k2:
        render_kpi_tile(
            "Pass Rate",
            pass_rate_txt,
            f"PASS: {pass_cnt} | FAIL: {fail_cnt}",
            tone="green" if (total_cnt > 0 and fail_cnt == 0) else ("amber" if pass_cnt > 0 else "red"),
        )
    with k3:
        render_kpi_tile("Mean Detection Latency", avg_det_txt, f"{len(det_vals)} measured run(s)", tone="cyan" if det_vals else "grey")
    with k4:
        render_kpi_tile("Mean Recovery Time", avg_rec_txt, f"{len(rec_vals)} recovery run(s)", tone="indigo" if rec_vals else "grey")

    if not filtered:
        st.warning("No test records match your current filter selection.")
        return

    # =========================================================================
    # VISUAL ANALYTICS: PASS/FAIL BY SCENARIO + LATENCY TREND
    # =========================================================================
    c_bar, c_line = st.columns(2, gap="medium")
    with c_bar:
        st.markdown("#### Pass / Fail Breakdown by Scenario")
        st.plotly_chart(_build_scenario_pass_fail_chart(filtered), use_container_width=True, key="rep_scen_bar")
    with c_line:
        st.markdown("#### Detection Latency & Recovery Trend")
        if det_vals or rec_vals:
            st.plotly_chart(_build_latency_trend_chart(filtered), use_container_width=True, key="rep_lat_line")
        else:
            st.info("No latency measurements recorded in the filtered test runs yet.")

    # =========================================================================
    # VALIDATION AUDIT TABLE (CLICKABLE) + SELECTED EVIDENCE INSPECTOR
    # =========================================================================
    table_rows = []
    for r in filtered:
        table_rows.append(
            {
                "Time": _fmt_time_short(r.get("timestamp")),
                "Source": str(r.get("data_source", "—")),
                "Scenario": str(r.get("scenario_name", "—")),
                "Verdict": "PASS" if bool(r.get("passed")) else "FAIL",
                "Expected VCU": str(r.get("expected_vcu_state", "—")),
                "Observed VCU": str(r.get("observed_vcu_state", "—")),
                "Expected DTC": str(r.get("expected_dtc") or "None"),
                "Observed DTCs": _normalize_dtcs(r.get("observed_dtcs")),
                "Det (ms)": f"{float(r['detection_latency_ms']):.2f}" if r.get("detection_latency_ms") is not None else "—",
                "Rec (ms)": f"{float(r['recovery_time_ms']):.2f}" if r.get("recovery_time_ms") is not None else "—",
                "Trace ID": _extract_trace_id(str(r.get("notes", ""))),
            }
        )

    col_tbl, col_insp = st.columns([1.45, 0.95], gap="medium")
    selected_idx = 0

    with col_tbl:
        st.markdown("#### Validation Test History (Click Row to Inspect)")
        df = pd.DataFrame(table_rows)

        def _style_verdict(row):
            if row["Verdict"] == "PASS":
                return ["background-color: rgba(34, 197, 139, 0.10); color: #A7F3D0;"] * len(row)
            return ["background-color: rgba(239, 83, 80, 0.20); color: #FCA5A5;"] * len(row)

        ev = st.dataframe(
            df.style.apply(_style_verdict, axis=1),
            use_container_width=True,
            hide_index=True,
            height=330,
            on_select="rerun",
            selection_mode="single-row",
            key="rep_audit_table",
        )
        sel = getattr(ev, "selection", None)
        if sel and getattr(sel, "rows", None):
            selected_idx = int(sel.rows[0])

    with col_insp:
        st.markdown("#### Selected Test Evidence")
        rec = filtered[min(selected_idx, len(filtered) - 1)]
        passed_flag = bool(rec.get("passed"))
        verdict_col = "#22C58B" if passed_flag else "#EF5350"
        det_str = f"{float(rec['detection_latency_ms']):.2f} ms" if rec.get("detection_latency_ms") is not None else "N/A"
        rec_str = f"{float(rec['recovery_time_ms']):.2f} ms" if rec.get("recovery_time_ms") is not None else "N/A"

        insp_rows = [
            ("Scenario", str(rec.get("scenario_name", "—")), "#31C8D2"),
            ("Verdict", "VERIFIED PASS" if passed_flag else "FAIL — MISMATCH", verdict_col),
            ("Data Source", str(rec.get("data_source", "—")), "#F4B740" if str(rec.get("data_source")).upper() == "SIMULATION" else "#31C8D2"),
            ("Timestamp", _fmt_ts(rec.get("timestamp")), "#A7B5C8"),
            ("Trace ID", _extract_trace_id(str(rec.get("notes", ""))), "#2563EB"),
            ("VCU State (Exp → Obs)", f"{rec.get('expected_vcu_state', '—')} → {rec.get('observed_vcu_state', '—')}", "#F2F6FC"),
            ("DTCs (Exp → Obs)", f"{rec.get('expected_dtc') or 'None'} → {_normalize_dtcs(rec.get('observed_dtcs'))}", "#FCA5A5" if _normalize_dtcs(rec.get("observed_dtcs")) != "None" else "#22C58B"),
            ("Detection / Recovery", f"{det_str}  |  {rec_str}", "#31C8D2"),
            ("Run ID", str(rec.get("run_id", "—")), "#8592A6"),
        ]
        render_kv_card(
            title="Audit Record Details",
            rows=insp_rows,
            badge_text="PASS" if passed_flag else "FAIL",
            badge_color=verdict_col,
        )
        if rec.get("notes"):
            st.caption(f"**Verdict Notes:** {rec['notes']}")

    # =========================================================================
    # EXPORT & REPORT GENERATION CENTER
    # =========================================================================
    st.markdown("#### Export Engineering Reports")
    summary_payload = {
        "source_filter": src_filter,
        "verdict_filter": verdict_filter,
        "scenario_filter": scen_filter,
        "total": total_cnt,
        "passed": pass_cnt,
        "failed": fail_cnt,
        "sim_count": sim_cnt,
        "hw_count": hw_cnt,
        "pass_rate_txt": pass_rate_txt,
        "avg_det_txt": avg_det_txt,
        "avg_rec_txt": avg_rec_txt,
    }
    ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")

    csv_bytes = df.to_csv(index=False).encode("utf-8")
    md_bytes = _generate_markdown_report(filtered, summary_payload, all_dtcs, ml_metrics).encode("utf-8")
    html_bytes = _generate_html_report(filtered, summary_payload, all_dtcs, ml_metrics).encode("utf-8")
    json_bundle = json.dumps(
        {
            "project": PROJECT_NAME,
            "generated_at": datetime.now().isoformat(),
            "summary": summary_payload,
            "test_results": filtered,
            "session_dtcs": [
                {
                    "code": d.code,
                    "name": getattr(d, "name", ""),
                    "severity": getattr(d, "severity", ""),
                    "active": d.active,
                    "occurrence_count": getattr(d, "occurrence_count", 1),
                    "last_seen": getattr(d, "last_seen", None),
                }
                for d in all_dtcs
            ],
            "ml_evaluation": ml_metrics,
        },
        indent=2,
        default=str,
    ).encode("utf-8")

    e1, e2, e3, e4 = st.columns(4, gap="small")
    with e1:
        st.download_button(
            "⬇ Export CSV Table",
            data=csv_bytes,
            file_name=f"autocore_test_results_{ts_tag}.csv",
            mime="text/csv",
            use_container_width=True,
            key="rep_dl_csv",
        )
    with e2:
        st.download_button(
            "⬇ Export JSON Audit Bundle",
            data=json_bundle,
            file_name=f"autocore_audit_bundle_{ts_tag}.json",
            mime="application/json",
            use_container_width=True,
            key="rep_dl_json",
        )
    with e3:
        st.download_button(
            "⬇ Export Markdown Report",
            data=md_bytes,
            file_name=f"autocore_report_{ts_tag}.md",
            mime="text/markdown",
            use_container_width=True,
            key="rep_dl_md",
        )
    with e4:
        st.download_button(
            "⬇ Export Printable HTML (PDF)",
            data=html_bytes,
            file_name=f"autocore_report_{ts_tag}.html",
            mime="text/html",
            type="primary",
            use_container_width=True,
            key="rep_dl_html",
        )

    # =========================================================================
    # OPTIONAL COLLAPSIBLE TEST RUNS & SESSION SUMMARY
    # =========================================================================
    get_runs_fn = getattr(repo, "get_test_runs", None)
    if callable(get_runs_fn):
        runs = get_runs_fn(limit=30)
        with st.expander(f"Persisted Test Sessions ({len(runs)} recorded)", expanded=False):
            if runs:
                st.dataframe(pd.DataFrame(runs), use_container_width=True, hide_index=True, height=180)
            else:
                st.caption("No test sessions recorded yet.")