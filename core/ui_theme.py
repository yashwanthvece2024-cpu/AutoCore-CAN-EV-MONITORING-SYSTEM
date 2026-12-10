"""Shared dark automotive engineering UI theme matching AutoCore-CAN EV Showcase-4."""

from typing import Dict, List, Tuple
import plotly.graph_objects as go
import streamlit as st

from config.settings import MODE_SIMULATION, PROJECT_NAME, SIMULATION_BANNER

CUSTOM_CSS = """
<style>
.stApp {
    background: radial-gradient(circle at top right, #0F1E3A 0%, #08101E 60%);
    color: #E6EDF7;
}
[data-testid="stSidebar"] {
    background-color: #0A1222;
    border-right: 1px solid #1B2E4B;
}
.block-container {
    padding-top: 1.1rem;
    padding-bottom: 1.5rem;
}

/* Top workstation header bar */
.ac-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    background: linear-gradient(90deg, #0D1930 0%, #10213D 100%);
    border: 1px solid #1E3A5F;
    border-radius: 10px;
    padding: 12px 18px;
    margin-bottom: 14px;
}
.ac-title {
    font-size: 1.25rem;
    font-weight: 700;
    color: #F8FAFC;
    letter-spacing: 0.3px;
}
.ac-subtitle {
    font-size: 0.78rem;
    color: #93A8C7;
}
.ac-pill-sim {
    display: inline-block;
    background: rgba(16, 185, 129, 0.14);
    border: 1px solid #10B981;
    color: #34D399;
    padding: 4px 12px;
    border-radius: 999px;
    font-family: monospace;
    font-size: 0.78rem;
    font-weight: 600;
}
.ac-pill-hw {
    display: inline-block;
    background: rgba(56, 189, 248, 0.15);
    border: 1px solid #38BDF8;
    color: #7DD3FC;
    padding: 4px 12px;
    border-radius: 999px;
    font-family: monospace;
    font-size: 0.78rem;
    font-weight: 600;
}
.ac-pill-conn {
    display: inline-block;
    margin-left: 8px;
    padding: 4px 10px;
    border-radius: 999px;
    font-family: monospace;
    font-size: 0.75rem;
    font-weight: 600;
}

/* Colored KPI status tiles (Page 1 & Page 9) */
.ac-kpi {
    border-radius: 10px;
    padding: 14px 16px;
    text-align: center;
    border: 1px solid #1E3A5F;
    margin-bottom: 10px;
}
.ac-kpi-green  { background: linear-gradient(180deg, #0D2F2A 0%, #0A1E24 100%); border-color: #10B981; }
.ac-kpi-blue   { background: linear-gradient(180deg, #0F294A 0%, #0B1A33 100%); border-color: #2563EB; }
.ac-kpi-indigo { background: linear-gradient(180deg, #1E1F4B 0%, #101633 100%); border-color: #6366F1; }
.ac-kpi-amber  { background: linear-gradient(180deg, #3A2A0E 0%, #1E1A12 100%); border-color: #F59E0B; }
.ac-kpi-red    { background: linear-gradient(180deg, #3E121B 0%, #200F18 100%); border-color: #EF4444; }
.ac-kpi-label  { font-size: 0.78rem; color: #9FB4D1; text-transform: uppercase; letter-spacing: 0.5px; }
.ac-kpi-value  { font-size: 1.35rem; font-weight: 700; color: #F8FAFC; margin-top: 4px; }
.ac-kpi-sub    { font-size: 0.76rem; color: #CBD5E1; margin-top: 2px; }

/* Dark automotive panel card */
.ac-card {
    background: #0E1A2F;
    border: 1px solid #1E3A5F;
    border-radius: 10px;
    padding: 14px 18px;
    margin-bottom: 12px;
}
.ac-card-title {
    font-size: 0.96rem;
    font-weight: 700;
    color: #E2E8F0;
    border-bottom: 1px solid #1B2E4B;
    padding-bottom: 8px;
    margin-bottom: 10px;
    display: flex;
    justify-content: space-between;
    align-items: center;
}
.ac-kv-row {
    display: flex;
    justify-content: space-between;
    padding: 5px 0;
    border-bottom: 1px dashed rgba(30, 58, 95, 0.55);
    font-size: 0.9rem;
}
.ac-kv-row:last-child { border-bottom: none; }
.ac-kv-key { color: #93A8C7; }
.ac-kv-val { font-family: monospace; font-weight: 700; color: #F1F5F9; }

/* Bottom status bar */
.ac-strip {
    background: #0D182C;
    border: 1px solid #1E3A5F;
    border-radius: 8px;
    padding: 10px 14px;
    font-size: 0.86rem;
    color: #CBD5E1;
}
</style>
"""


def inject_theme() -> None:
    """Inject the global AutoCore-CAN EV dark automotive CSS."""
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


def render_top_header(mode: str, connected: bool, active_fault_mode: str) -> None:
    """Render the Showcase-4 top application bar with mode and connection pills."""
    mode_pill = (
        f'<span class="ac-pill-sim">{SIMULATION_BANNER}</span>'
        if mode == MODE_SIMULATION
        else '<span class="ac-pill-hw">LIVE HARDWARE MODE — USB SERIAL</span>'
    )
    conn_bg = "rgba(16,185,129,0.16)" if connected else "rgba(239,68,68,0.16)"
    conn_fg = "#34D399" if connected else "#F87171"
    conn_border = "#10B981" if connected else "#EF4444"
    conn_txt = "CONNECTED" if connected else "DISCONNECTED"
    conn_pill = (
        f'<span class="ac-pill-conn" style="background:{conn_bg};color:{conn_fg};'
        f'border:1px solid {conn_border};">{conn_txt} | {active_fault_mode}</span>'
    )

    st.markdown(
        f"""
        <div class="ac-header">
            <div>
                <div class="ac-title">{PROJECT_NAME}</div>
                <div class="ac-subtitle">EV ECU-in-the-Loop Validation, CAN Fault Detection &amp; Diagnostic Platform</div>
            </div>
            <div>{mode_pill}{conn_pill}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpi_tile(label: str, value: str, subtitle: str = "", tone: str = "blue") -> None:
    """Render a colored KPI tile (green, blue, indigo, amber, red)."""
    st.markdown(
        f"""
        <div class="ac-kpi ac-kpi-{tone}">
            <div class="ac-kpi-label">{label}</div>
            <div class="ac-kpi-value">{value}</div>
            <div class="ac-kpi-sub">{subtitle}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kv_card(
    title: str,
    rows: List[Tuple[str, str, str]],
    badge_text: str = "",
    badge_color: str = "#38BDF8",
) -> None:
    """
    Render a structured dark telemetry card.
    `rows` is a list of (label, value, hex_color).
    """
    badge_html = (
        f'<span style="font-size:0.74rem;font-family:monospace;padding:2px 8px;'
        f'border-radius:4px;border:1px solid {badge_color};color:{badge_color};">'
        f"{badge_text}</span>"
        if badge_text
        else ""
    )
    rows_html = "".join(
        f'<div class="ac-kv-row">'
        f'<span class="ac-kv-key">{k}</span>'
        f'<span class="ac-kv-val" style="color:{color};">{v}</span>'
        f"</div>"
        for k, v, color in rows
    )
    st.markdown(
        f"""
        <div class="ac-card">
            <div class="ac-card-title"><span>{title}</span>{badge_html}</div>
            {rows_html}
        </div>
        """,
        unsafe_allow_html=True,
    )


def apply_dark_plotly_layout(fig: go.Figure, height: int = 230, y_title: str = "") -> go.Figure:
    """Style Plotly figures to blend seamlessly into the Showcase-4 dark cards."""
    fig.update_layout(
        height=height,
        margin=dict(l=40, r=16, t=14, b=32),
        paper_bgcolor="rgba(14, 26, 47, 0.0)",
        plot_bgcolor="rgba(10, 18, 34, 0.65)",
        font=dict(color="#CBD5E1", size=11),
        xaxis=dict(gridcolor="rgba(30, 58, 95, 0.45)", showline=False),
        yaxis=dict(title=y_title, gridcolor="rgba(30, 58, 95, 0.45)", showline=False),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    return fig