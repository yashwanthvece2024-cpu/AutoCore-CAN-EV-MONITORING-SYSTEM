"""PAGE 06 — DTC Manager (Project-Defined Non-OEM Diagnostic Registry) for AutoCore-CAN EV."""

from datetime import datetime
import re
from typing import Any, Dict, List, Optional, Tuple
import pandas as pd
import streamlit as st

from communication.can_decoder import describe_frame
from communication.serial_transport import SerialTransport
from config.can_protocol import CAN_ID_BMS_STATUS, CAN_ID_VCU_STATUS, DTC_CATALOG, KNOWN_CAN_IDS
from config.settings import MODE_SIMULATION
from core.event_manager import EventManager
from core.ui_theme import render_kpi_tile, render_kv_card
from database.repositories import AutoCoreRepository

# Fallback descriptions aligned with locked project-defined DTC catalog (Non-OEM)
PROJECT_DTC_DESCRIPTIONS: Dict[str, Tuple[str, str]] = {
    "C00101": ("BMS communication timeout", "CRITICAL"),
    "C00102": ("Battery voltage outside configured test range", "CRITICAL"),
    "C00103": ("Rolling-counter mismatch", "WARNING"),
    "C00104": ("Unknown CAN identifier", "WARNING"),
    "C00105": ("Abnormal message frequency", "CRITICAL"),
    "C00106": ("Repeated/stale sequence", "WARNING"),
}


def _fmt_ts(ts: Optional[float]) -> str:
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _fmt_time_short(ts: Optional[float]) -> str:
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3]


def _extract_trace_id(notes: str) -> str:
    if not notes:
        return "—"
    match = re.search(r"(TRC-[A-Za-z0-9_-]+)", notes)
    return match.group(1) if match else "—"


def _find_linked_test_evidence(dtc_code: str, test_results: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Find the most recent SQLite validation test result that observed or expected this DTC."""
    for tr in test_results:
        obs = str(tr.get("observed_dtcs") or "")
        exp = str(tr.get("expected_dtc") or "")
        if dtc_code in obs or dtc_code == exp:
            return tr
    return None


def _find_associated_can_frame(dtc_code: str, dtc_ts: float, frames: list) -> Optional[Any]:
    """Find the closest relevant CAN frame in the live buffer associated with a DTC."""
    if not frames:
        return None

    candidates = []
    for f in reversed(frames[-300:]):
        if dtc_code == "C00104" and f.arbitration_id not in KNOWN_CAN_IDS:
            candidates.append(f)
        elif dtc_code == "C00101" and f.arbitration_id == CAN_ID_VCU_STATUS:
            candidates.append(f)
        elif dtc_code in ("C00102", "C00103", "C00105", "C00106") and f.arbitration_id == CAN_ID_BMS_STATUS:
            candidates.append(f)

    pool = candidates if candidates else list(reversed(frames[-100:]))
    best = min(pool, key=lambda f: abs(f.timestamp - dtc_ts))
    return best


def _clear_local_dtc_registry(em: EventManager) -> None:
    """Clear only the local dashboard/simulator DTC session registry cleanly."""
    mgr = em.dtc_manager
    if hasattr(mgr, "clear") and callable(mgr.clear):
        mgr.clear()
    elif hasattr(mgr, "reset") and callable(mgr.reset):
        mgr.reset()
    elif hasattr(mgr, "_dtcs") and isinstance(mgr._dtcs, dict):
        mgr._dtcs.clear()


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render PAGE 06 — DTC Manager."""
    st.markdown(
        '<div style="font-size:0.74rem;color:#8592A6;margin-bottom:2px;">'
        'ECU-in-the-Loop Validation Workstation / <span style="color:#A7B5C8;">DTC Manager</span></div>'
        '<div style="font-size:1.35rem;font-weight:700;color:#F2F6FC;margin-bottom:8px;">06. DTC Manager</div>',
        unsafe_allow_html=True,
    )

    with st.expander("ℹ What is DTC Manager & why is it important?", expanded=False):
        st.markdown(
            "- **Purpose:** Displays all active and resolved Diagnostic Trouble Codes (`C00101`–`C00106`) registered by the STM32 VCU with full occurrence counts, timestamps, and forensic evidence.\n"
            "- **Why it matters:** Proves that faults are not only detected transiently, but properly latched, tracked, and resolved upon recovery—separating **Active** vs. **Resolved** counts.\n"
            "- **How to use:** Filter by Active/Resolved or Severity, search by code/description, **click any DTC row** to inspect its linked CAN frame, raw payload, Trace ID, and latency on the right, or export CSV."
        )

    # Mandatory non-OEM disclosure banner
    st.markdown(
        """
        <div style="background:rgba(244,183,64,0.10);border:1px solid #F4B740;border-left:4px solid #F4B740;
                    border-radius:7px;padding:8px 14px;margin-bottom:12px;font-size:0.80rem;color:#FDE68A;">
            <b>PROJECT-DEFINED DTCs &mdash; NOT OEM STANDARD CODES.</b>
            Codes <code>C00101</code>&ndash;<code>C00106</code> are custom AutoCore-CAN EV validation identifiers
            mapped to STM32 VCU fault rules (not ISO 14229 / SAE J2012 OEM fault codes).
        </div>
        """,
        unsafe_allow_html=True,
    )

    mode = em.transport.mode
    is_hw = isinstance(em.transport, SerialTransport)
    connected = em.transport.is_connected()

    all_dtcs = em.dtc_manager.get_all_dtcs()
    active_dtcs = em.dtc_manager.get_active_dtcs()
    resolved_dtcs = [d for d in all_dtcs if not d.active]
    critical_active = [d for d in active_dtcs if str(getattr(d, "severity", "")).upper() == "CRITICAL"]

    test_results = repo.get_test_results(limit=200)
    frames = list(em.can_frames)

    # =========================================================================
    # TOP 4 KPI STATUS TILES
    # =========================================================================
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_tile(
            "Active DTCs",
            str(len(active_dtcs)),
            "Currently latched faults",
            tone="red" if active_dtcs else "green",
        )
    with k2:
        render_kpi_tile(
            "Critical Active",
            str(len(critical_active)),
            "Safe-state / torque cutoff",
            tone="red" if critical_active else "grey",
        )
    with k3:
        render_kpi_tile(
            "Resolved DTCs",
            str(len(resolved_dtcs)),
            "Cleared after recovery",
            tone="cyan" if resolved_dtcs else "grey",
        )
    with k4:
        render_kpi_tile(
            "Session Total DTCs",
            str(len(all_dtcs)),
            f"Source: {mode}",
            tone="blue",
        )

    # =========================================================================
    # FILTER, SEARCH & HONEST CLEAR TOOLBAR
    # =========================================================================
    f1, f2, f3, f4, f5 = st.columns([1.0, 1.0, 1.65, 1.15, 1.25], gap="small")
    with f1:
        status_filter = st.selectbox(
            "State Filter",
            options=["ALL", "ACTIVE", "RESOLVED"],
            index=0,
            key="dtc_status_filter",
        )
    with f2:
        sev_filter = st.selectbox(
            "Severity Filter",
            options=["ALL", "CRITICAL", "WARNING", "INFO"],
            index=0,
            key="dtc_sev_filter",
        )
    with f3:
        search_q = st.text_input(
            "Search DTCs",
            placeholder="Search code (C00102), description, ECU...",
            key="dtc_search_q",
        )
    with f4:
        st.markdown("<div style='height:27px'></div>", unsafe_allow_html=True)
        if st.button(
            "Clear Session View",
            help="Clears dashboard session DTC history only — does NOT claim physical STM32 DTC clear.",
            use_container_width=True,
            key="dtc_clear_session",
        ):
            _clear_local_dtc_registry(em)
            st.session_state["dtc_notice"] = (
                "info",
                "Dashboard session DTC view cleared. Physical embedded ECU memory (if connected) was NOT modified.",
            )
            st.rerun()
    with f5:
        st.markdown("<div style='height:27px'></div>", unsafe_allow_html=True)
        if st.button(
            "Request ECU Clear",
            help="Requests physical STM32 DTC clear only when verified Live Hardware is connected.",
            use_container_width=True,
            disabled=(not is_hw) or (not connected),
            key="dtc_clear_hw",
        ):
            sent = em.transport.send_command("CLEAR_DTC", None)
            if sent:
                st.session_state["dtc_notice"] = (
                    "warning",
                    "CLEAR_DTC command forwarded to ESP32 serial bridge. Physical DTCs remain unconfirmed as cleared until STM32 replies with 0 active faults.",
                )
            else:
                st.session_state["dtc_notice"] = (
                    "error",
                    "Failed to send CLEAR_DTC command over serial link.",
                )
            st.rerun()

    if st.session_state.get("dtc_notice"):
        kind, msg = st.session_state.pop("dtc_notice")
        if kind == "warning":
            st.warning(msg)
        elif kind == "error":
            st.error(msg)
        else:
            st.info(msg)

    # =========================================================================
    # FILTERED DTC TABLE + EVIDENCE INSPECTOR SPLIT
    # =========================================================================
    q = search_q.strip().lower()
    filtered_dtcs = []
    for d in sorted(all_dtcs, key=lambda x: (not x.active, -x.last_seen)):
        st_lbl = "ACTIVE" if d.active else "RESOLVED"
        sev_lbl = str(getattr(d, "severity", "WARNING")).upper()
        desc_txt = getattr(d, "name", "") or PROJECT_DTC_DESCRIPTIONS.get(d.code, ("Project DTC", "WARNING"))[0]
        ecu_txt = str(getattr(d, "ecu", "STM32_VCU"))

        if status_filter != "ALL" and st_lbl != status_filter:
            continue
        if sev_filter != "ALL" and sev_lbl != sev_filter:
            continue
        if q and q not in f"{d.code} {desc_txt} {ecu_txt} {st_lbl} {sev_lbl}".lower():
            continue
        filtered_dtcs.append(d)

    col_tbl, col_insp = st.columns([1.35, 1.0], gap="medium")

    selected_idx = 0
    with col_tbl:
        st.markdown("#### Diagnostic Trouble Code Registry")
        if filtered_dtcs:
            rows = []
            for d in filtered_dtcs:
                tr = _find_linked_test_evidence(d.code, test_results)
                trace_id = _extract_trace_id(str(tr.get("notes", ""))) if tr else "—"
                lat_val = (
                    f"{float(tr['detection_latency_ms']):.1f} ms"
                    if (tr and tr.get("detection_latency_ms") is not None)
                    else "—"
                )
                desc_txt = getattr(d, "name", "") or PROJECT_DTC_DESCRIPTIONS.get(d.code, ("Project DTC", "WARNING"))[0]
                rows.append(
                    {
                        "Code": d.code,
                        "Description": desc_txt,
                        "Severity": str(getattr(d, "severity", "WARNING")).upper(),
                        "ECU Source": str(getattr(d, "ecu", "STM32_VCU")),
                        "State": "ACTIVE" if d.active else "RESOLVED",
                        "Count": int(getattr(d, "occurrence_count", 1)),
                        "First Seen": _fmt_time_short(getattr(d, "first_seen", None)),
                        "Last Seen": _fmt_time_short(getattr(d, "last_seen", None)),
                        "Latency": lat_val,
                        "Trace ID": trace_id,
                    }
                )

            df = pd.DataFrame(rows)

            def _style_dtc_row(row):
                if row["State"] == "ACTIVE":
                    return ["background-color: rgba(239, 83, 80, 0.20); color: #FCA5A5;"] * len(row)
                return ["background-color: rgba(34, 197, 139, 0.08); color: #A7F3D0;"] * len(row)

            table_event = st.dataframe(
                df.style.apply(_style_dtc_row, axis=1),
                use_container_width=True,
                hide_index=True,
                height=340,
                on_select="rerun",
                selection_mode="single-row",
                key="dtc_registry_table",
            )
            sel = getattr(table_event, "selection", None)
            if sel and getattr(sel, "rows", None):
                selected_idx = int(sel.rows[0])

            st.download_button(
                "⬇ Export DTC Registry (CSV)",
                data=df.to_csv(index=False).encode("utf-8"),
                file_name=f"autocore_dtcs_{datetime.now().strftime('%H%M%S')}.csv",
                mime="text/csv",
                key="dtc_export_csv",
            )
        else:
            st.info(
                "No DTCs match the active filters yet. Inject a fault on **05 Fault Injection** "
                "(e.g., `INVALID_VOLTAGE` or `TIMEOUT`) to register live DTC evidence."
            )

    with col_insp:
        st.markdown("#### DTC Evidence Inspector")
        if filtered_dtcs:
            safe_idx = min(selected_idx, len(filtered_dtcs) - 1)
            sel_dtc = filtered_dtcs[safe_idx]
            tr = _find_linked_test_evidence(sel_dtc.code, test_results)
            assoc_frame = _find_associated_can_frame(sel_dtc.code, sel_dtc.last_seen, frames)

            desc_txt = getattr(sel_dtc, "name", "") or PROJECT_DTC_DESCRIPTIONS.get(sel_dtc.code, ("Project DTC", "WARNING"))[0]
            sev_txt = str(getattr(sel_dtc, "severity", "WARNING")).upper()
            state_txt = "ACTIVE (LATCHED)" if sel_dtc.active else "RESOLVED (RECOVERED)"
            state_col = "#EF5350" if sel_dtc.active else "#22C58B"

            if assoc_frame is not None:
                frame_id_txt = f"{assoc_frame.id_hex} ({assoc_frame.direction})"
                raw_payload_txt = assoc_frame.payload_hex or "—"
                decoded_txt = describe_frame(assoc_frame).get("description", "—")
            else:
                frame_id_txt = "Not in current ring buffer"
                raw_payload_txt = "—"
                decoded_txt = "—"

            trace_id_txt = _extract_trace_id(str(tr.get("notes", ""))) if tr else "Not linked to a validation run"
            lat_txt = (
                f"{float(tr['detection_latency_ms']):.2f} ms"
                if (tr and tr.get("detection_latency_ms") is not None)
                else "Unavailable"
            )
            vcu_state_txt = (
                str(tr.get("observed_vcu_state"))
                if (tr and tr.get("observed_vcu_state"))
                else (em.latest_vcu.state.name if em.latest_vcu else "Unknown")
            )
            rec_status_txt = (
                f"Recovered ({float(tr['recovery_time_ms']):.1f} ms)"
                if (tr and tr.get("recovery_time_ms") is not None)
                else ("Resolved" if not sel_dtc.active else "Active — Awaiting Recovery")
            )

            ev_rows = [
                ("DTC Code & Classification", f"{sel_dtc.code} (Project-Defined, Non-OEM)", "#31C8D2"),
                ("Description", desc_txt, "#F2F6FC"),
                ("Severity / ECU Source", f"{sev_txt}  |  {getattr(sel_dtc, 'ecu', 'STM32_VCU')}", "#F4B740" if sev_txt == "WARNING" else "#EF5350"),
                ("Status & Occurrences", f"{state_txt} (x{getattr(sel_dtc, 'occurrence_count', 1)})", state_col),
                ("First Seen Timestamp", _fmt_ts(getattr(sel_dtc, "first_seen", None)), "#A7B5C8"),
                ("Last Seen / Detection Time", _fmt_ts(getattr(sel_dtc, "last_seen", None)), "#A7B5C8"),
                ("Associated CAN Frame", frame_id_txt, "#31C8D2"),
                ("Raw Payload (Hex)", raw_payload_txt, "#F2F6FC"),
                ("Decoded Signal", decoded_txt, "#CBD5E1"),
                ("Detection Latency", lat_txt, "#31C8D2"),
                ("Linked Trace ID", trace_id_txt, "#2563EB"),
                ("Observed VCU State", vcu_state_txt, "#F4B740"),
                ("Recovery Status", rec_status_txt, "#22C58B" if not sel_dtc.active else "#EF5350"),
                ("Data Source", str(getattr(sel_dtc, "data_source", mode)), "#A7B5C8"),
            ]
            render_kv_card(
                title=f"Forensic Evidence — {sel_dtc.code}",
                rows=ev_rows,
                badge_text="ACTIVE" if sel_dtc.active else "RESOLVED",
                badge_color=state_col,
            )
        else:
            st.caption("Select any DTC row on the left to inspect its raw CAN frame, Trace ID, and VCU recovery evidence.")

    # =========================================================================
    # COLLAPSIBLE PROJECT DTC CATALOG REFERENCE (C00101–C00106)
    # =========================================================================
    with st.expander("Project-Defined DTC Catalog Reference (C00101 – C00106, Non-OEM)", expanded=False):
        cat_rows = []
        for code, (default_desc, default_sev) in PROJECT_DTC_DESCRIPTIONS.items():
            entry = DTC_CATALOG.get(code, {}) if isinstance(DTC_CATALOG, dict) else {}
            cat_rows.append(
                {
                    "DTC Code": code,
                    "Description": entry.get("name", default_desc),
                    "Severity": entry.get("severity", default_sev),
                    "Source ECU": "STM32F103 VCU",
                    "Classification": "Project-Defined (Non-OEM)",
                }
            )
        st.dataframe(pd.DataFrame(cat_rows), use_container_width=True, hide_index=True)