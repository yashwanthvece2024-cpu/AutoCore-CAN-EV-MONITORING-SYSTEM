"""Page 2 — Engineering-Grade Live CAN Monitor (Showcase-4 Layout)."""

from collections import defaultdict
from datetime import datetime
import time
from typing import Dict, List
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from communication.can_decoder import describe_frame
from config.can_protocol import KNOWN_CAN_IDS
from core.event_manager import EventManager
from core.ui_theme import apply_dark_plotly_layout
from database.repositories import AutoCoreRepository


def _compute_frequencies_hz(frames) -> Dict[int, float]:
    """Estimate per-CAN-ID frequency in Hz from buffered timestamps."""
    ts_by_id: Dict[int, List[float]] = defaultdict(list)
    for f in frames:
        ts_by_id[f.arbitration_id].append(f.timestamp)

    freqs: Dict[int, float] = {}
    for arb_id, ts_list in ts_by_id.items():
        if len(ts_list) < 2:
            freqs[arb_id] = 0.0
        else:
            span = ts_list[-1] - ts_list[0]
            freqs[arb_id] = round((len(ts_list) - 1) / span, 2) if span > 1e-6 else 0.0
    return freqs


def _build_traffic_rate_chart(frames) -> tuple[go.Figure, float]:
    """Compute frames-per-second time series and return a Showcase-4 styled Plotly chart."""
    buckets: Dict[int, int] = defaultdict(int)
    for f in frames:
        buckets[int(f.timestamp)] += 1

    sorted_secs = sorted(buckets.keys())[-30:]
    x_labels = [datetime.fromtimestamp(s).strftime("%H:%M:%S") for s in sorted_secs]
    y_counts = [buckets[s] for s in sorted_secs]
    current_rate = float(y_counts[-1]) if y_counts else 0.0

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=x_labels,
            y=y_counts,
            mode="lines+markers",
            name="CAN Traffic Rate",
            line=dict(color="#38BDF8", width=2.2),
            marker=dict(size=5, color="#7DD3FC"),
            fill="tozeroy",
            fillcolor="rgba(56, 189, 248, 0.14)",
        )
    )
    apply_dark_plotly_layout(fig, height=200, y_title="msg/s")
    return fig, current_rate


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render Page 2: Live CAN Monitor matching Showcase-4."""
    st.markdown("### Live CAN Monitor")

    frames = list(em.can_frames)
    all_ids = sorted({f.id_hex for f in frames}) if frames else []

    # --- Top Filter & Control Row ---
    c1, c2, c3, c4, c5, c6 = st.columns([1.4, 1.0, 1.1, 1.1, 0.85, 0.85])
    with c1:
        selected_ids = st.multiselect("CAN ID", options=all_ids, default=all_ids)
    with c2:
        direction_filter = st.selectbox("Direction", options=["ALL", "TX", "RX"])
    with c3:
        category_filter = st.selectbox(
            "Type",
            options=["ALL", "BMS_TELEMETRY", "VCU_STATUS", "OTHER_OR_UNKNOWN"],
        )
    with c4:
        time_window = st.selectbox(
            "Time Range",
            options=["All Buffered", "Last 10 s", "Last 30 s", "Last 60 s"],
        )
    with c5:
        st.markdown("<div style='height:27px'></div>", unsafe_allow_html=True)
        if not em.is_paused:
            if st.button("Pause", use_container_width=True):
                em.is_paused = True
                st.rerun()
        else:
            if st.button("Resume", use_container_width=True, type="primary"):
                em.is_paused = False
                st.rerun()
    with c6:
        st.markdown("<div style='height:27px'></div>", unsafe_allow_html=True)
        if st.button("Clear", use_container_width=True):
            em.clear_logs()
            st.rerun()

    fault_only = st.checkbox("Show fault-related frames only", value=False)

    if not frames:
        st.info("No CAN frames in buffer yet. Click **Connect** in the sidebar and enable **Auto-Stream** or **Step**.")
        return

    freqs_hz = _compute_frequencies_hz(frames)
    now_ts = time.time()
    window_map = {"Last 10 s": 10.0, "Last 30 s": 30.0, "Last 60 s": 60.0}
    cutoff_ts = now_ts - window_map[time_window] if time_window in window_map else 0.0

    rows = []
    for frame in reversed(frames):
        if selected_ids and frame.id_hex not in selected_ids:
            continue
        if direction_filter != "ALL" and frame.direction != direction_filter:
            continue
        if frame.timestamp < cutoff_ts:
            continue

        info = describe_frame(frame)
        category = info["category"]
        if category_filter != "ALL" and category != category_filter:
            continue

        is_fault_frame = (
            frame.status != "OK"
            or frame.arbitration_id not in KNOWN_CAN_IDS
            or (category == "VCU_STATUS" and "Flags 0x00" not in info["description"])
        )
        if fault_only and not is_fault_frame:
            continue

        rows.append(
            {
                "Time": datetime.fromtimestamp(frame.timestamp).strftime("%H:%M:%S.%f")[:-3],
                "ID": frame.id_hex,
                "Dir": frame.direction,
                "DLC": frame.dlc,
                "Data (Hex)": frame.payload_hex,
                "Description": info["description"],
                "Freq (Hz)": freqs_hz.get(frame.arbitration_id, 0.0),
                "Status": frame.status,
                "Source": frame.data_source,
            }
        )
        if len(rows) >= 250:
            break

    status_label = "PAUSED" if em.is_paused else "LIVE"
    st.caption(
        f"Capture: **{status_label}** | Showing **{len(rows)}** matching frames "
        f"(ring buffer: **{len(frames)} / 2000**)"
    )

    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True, height=340)
    else:
        st.warning("No CAN frames match the selected filters.")

    # --- Bottom Panel: Live CAN Traffic Rate Chart (Showcase-4 Panel 2) ---
    fig, current_rate = _build_traffic_rate_chart(frames)
    st.markdown(
        f'<div class="ac-card-title" style="margin-top:8px;">'
        f'<span>CAN Traffic Rate</span>'
        f'<span style="background:#0F294A;border:1px solid #2563EB;color:#7DD3FC;'
        f'padding:2px 10px;border-radius:6px;font-family:monospace;font-size:0.82rem;">'
        f'{current_rate:.0f} msg/s</span></div>',
        unsafe_allow_html=True,
    )
    st.plotly_chart(fig, use_container_width=True, key="can_traffic_rate_chart")