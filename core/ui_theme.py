"""Shared dark industrial automotive UI design system for AutoCore-CAN EV."""

import time
from typing import List, Tuple
import plotly.graph_objects as go
import streamlit as st

from config.settings import MODE_SIMULATION, PROJECT_NAME

PLATFORM_VERSION = "v2.6.0"

CUSTOM_CSS = """
<style>
/* =========================================================================
   1. REMOVE STREAMLIT DEFAULT CHROME & WASTED SPACE
   ========================================================================= */
header[data-testid="stHeader"],
[data-testid="stToolbar"],
[data-testid="stDecoration"],
[data-testid="stStatusWidget"],
#MainMenu,
footer {
    display: none !important;
    height: 0 !important;
    visibility: hidden !important;
}

.stApp {
    background-color: #07111F;
    color: #F2F6FC;
}

[data-testid="stAppViewContainer"] > .main {
    padding-top: 0 !important;
}

.block-container {
    padding-top: 0.85rem !important;
    padding-bottom: 2.0rem !important;
    padding-left: 1.6rem !important;
    padding-right: 1.6rem !important;
    max-width: 100% !important;
}

/* =========================================================================
   2. INDUSTRIAL LEFT SIDEBAR — ZERO OVERLAP, CLEAN SPACING, FULL FIT
   ========================================================================= */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #0A1527 0%, #07101E 100%);
    border-right: 1px solid #1E3658;
    min-width: 288px !important;
    max-width: 296px !important;
}

[data-testid="stSidebarHeader"] {
    display: none !important;
    height: 0 !important;
    min-height: 0 !important;
    padding: 0 !important;
    margin: 0 !important;
}

[data-testid="stSidebarUserContent"] {
    padding: 0.75rem 0.85rem 0.85rem 0.85rem !important;
}

/* Reset Streamlit's internal block/markdown margins to prevent element overlap */
[data-testid="stSidebar"] [data-testid="stVerticalBlock"],
[data-testid="stSidebar"] [data-testid="stVerticalBlockBorderWrapper"] {
    gap: 0.22rem !important;
}

[data-testid="stSidebar"] [data-testid="stElementContainer"],
[data-testid="stSidebar"] .element-container,
[data-testid="stSidebar"] [data-testid="stMarkdown"],
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] {
    margin: 0 !important;
    padding: 0 !important;
    min-height: 0 !important;
}

[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] > div {
    margin: 0 !important;
    padding: 0 !important;
}

.ac-brand {
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 2px 4px 10px 4px;
    border-bottom: 1px solid #1E3658;
    margin-bottom: 4px;
}
.ac-brand-icon {
    width: 36px;
    height: 36px;
    border-radius: 8px;
    background: linear-gradient(135deg, #132847 0%, #1C3F70 100%);
    border: 1px solid #31C8D2;
    display: flex;
    align-items: center;
    justify-content: center;
    font-family: monospace;
    font-weight: 800;
    color: #31C8D2;
    font-size: 0.90rem;
    flex-shrink: 0;
}
.ac-brand-title {
    font-size: 1.02rem;
    font-weight: 700;
    color: #F2F6FC;
    line-height: 1.2;
    letter-spacing: 0.2px;
}
.ac-brand-sub {
    font-size: 0.70rem;
    color: #8592A6;
    font-family: monospace;
}

/* Group headers with clean separation above and below */
.ac-nav-group {
    display: block;
    font-size: 0.66rem;
    font-weight: 700;
    color: #64748B;
    text-transform: uppercase;
    letter-spacing: 0.95px;
    padding: 8px 6px 3px 6px;
    margin: 0;
    line-height: 1.25;
}

/* Compact single-line industrial navigation buttons */
[data-testid="stSidebar"] .stButton {
    margin: 0 !important;
    padding: 0 !important;
}

[data-testid="stSidebar"] .stButton > button {
    width: 100%;
    min-height: 32px !important;
    height: 32px !important;
    padding: 0 0.75rem !important;
    margin: 0 !important;
    border-radius: 6px !important;
    font-size: 0.83rem !important;
    font-weight: 500 !important;
    line-height: 1 !important;
    justify-content: flex-start !important;
    text-align: left !important;
    white-space: nowrap !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    transition: all 0.14s ease;
}

[data-testid="stSidebar"] .stButton > button p {
    font-size: 0.83rem !important;
    white-space: nowrap !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    margin: 0 !important;
}

[data-testid="stSidebar"] .stButton > button[kind="secondary"] {
    background-color: transparent !important;
    color: #A7B5C8 !important;
    border: 1px solid transparent !important;
}
[data-testid="stSidebar"] .stButton > button[kind="secondary"]:hover {
    background-color: #13243B !important;
    color: #F2F6FC !important;
    border-color: #1E3658 !important;
}
[data-testid="stSidebar"] .stButton > button[kind="primary"] {
    background: linear-gradient(90deg, rgba(37,99,235,0.34) 0%, rgba(19,36,59,0.96) 100%) !important;
    color: #F2F6FC !important;
    border: 1px solid #2563EB !important;
    border-left: 3px solid #31C8D2 !important;
    font-weight: 600 !important;
}

/* Sidebar lower system connection summary — clean margin above and below */
.ac-side-conn {
    background-color: #0E1B2F;
    border: 1px solid #1E3658;
    border-radius: 8px;
    padding: 9px 11px;
    margin: 8px 0 6px 0;
    font-size: 0.74rem;
    box-sizing: border-box;
}
.ac-side-conn-title {
    color: #94A3B8;
    font-size: 0.65rem;
    text-transform: uppercase;
    letter-spacing: 0.8px;
    font-weight: 700;
    margin-bottom: 5px;
    border-bottom: 1px solid #1A2D4A;
    padding-bottom: 4px;
}
.ac-side-row {
    display: flex;
    justify-content: space-between;
    padding: 2px 0;
}
.ac-side-k { color: #8592A6; }
.ac-side-v { font-family: monospace; font-weight: 600; }

/* Tactile bordered Start Sim / Reconnect / Disconnect row */
[data-testid="stSidebar"] [data-testid="stHorizontalBlock"] {
    gap: 0.45rem !important;
    margin-top: 2px !important;
    margin-bottom: 2px !important;
}
[data-testid="stSidebar"] [data-testid="stHorizontalBlock"] .stButton > button {
    background-color: #13243B !important;
    border: 1px solid #2A4365 !important;
    color: #E2E8F0 !important;
    justify-content: center !important;
    text-align: center !important;
    font-weight: 600 !important;
    height: 32px !important;
    min-height: 32px !important;
    padding: 0 0.5rem !important;
}
[data-testid="stSidebar"] [data-testid="stHorizontalBlock"] .stButton > button:hover:not(:disabled) {
    background-color: #1E3A5F !important;
    border-color: #31C8D2 !important;
    color: #FFFFFF !important;
}
[data-testid="stSidebar"] [data-testid="stHorizontalBlock"] .stButton > button:disabled {
    opacity: 0.45 !important;
    border-color: #1A2D4A !important;
}

[data-testid="stSidebar"] [data-testid="stCheckbox"] {
    margin-top: 4px !important;
    padding-left: 2px !important;
}

/* =========================================================================
   3. GLOBAL TOP WORKSTATION HEADER BAR
   ========================================================================= */
.ac-topbar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    background: linear-gradient(90deg, #0D1A2E 0%, #122542 100%);
    border: 1px solid #1E3658;
    border-radius: 9px;
    padding: 10px 16px;
    margin-bottom: 14px;
    flex-wrap: wrap;
    gap: 8px;
}
.ac-top-left {
    display: flex;
    align-items: center;
    gap: 12px;
}
.ac-top-title {
    font-size: 1.02rem;
    font-weight: 700;
    color: #F2F6FC;
}
.ac-top-crumb {
    font-size: 0.82rem;
    color: #31C8D2;
    font-family: monospace;
    padding-left: 12px;
    border-left: 1px solid #1E3658;
}
.ac-top-right {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 7px;
}
.ac-pill {
    display: inline-block;
    padding: 4px 10px;
    border-radius: 6px;
    font-family: monospace;
    font-size: 0.74rem;
    font-weight: 600;
}

/* =========================================================================
   4. WORKSTATION HERO, KPI TILES, CARDS & PROTOCOL GAP NOTICE
   ========================================================================= */
.ac-hero {
    background: linear-gradient(90deg, #0E1B2F 0%, #132845 100%);
    border: 1px solid #1E3658;
    border-left: 4px solid #2563EB;
    border-radius: 10px;
    padding: 15px 20px;
    margin-bottom: 12px;
}
.ac-hero-title {
    font-size: 1.45rem;
    font-weight: 700;
    color: #F2F6FC;
    margin: 0;
    line-height: 1.2;
}
.ac-hero-sub {
    font-size: 0.86rem;
    color: #A7B5C8;
    margin-top: 4px;
}

.ac-kpi {
    background-color: #0E1B2F;
    border: 1px solid #1E3658;
    border-top: 3px solid #2563EB;
    border-radius: 9px;
    padding: 13px 15px;
    min-height: 96px;
    margin-bottom: 10px;
}
.ac-kpi-green  { border-top-color: #22C58B; }
.ac-kpi-blue   { border-top-color: #2563EB; }
.ac-kpi-cyan   { border-top-color: #31C8D2; }
.ac-kpi-indigo { border-top-color: #6366F1; }
.ac-kpi-amber  { border-top-color: #F4B740; }
.ac-kpi-red    { border-top-color: #EF5350; }
.ac-kpi-grey   { border-top-color: #8592A6; }
.ac-kpi-label  { font-size: 0.72rem; color: #A7B5C8; text-transform: uppercase; letter-spacing: 0.6px; font-weight: 600; }
.ac-kpi-value  { font-size: 1.22rem; font-weight: 700; color: #F2F6FC; margin-top: 5px; font-family: monospace; }
.ac-kpi-sub    { font-size: 0.74rem; color: #8592A6; margin-top: 3px; }

.ac-card {
    background-color: #0E1B2F;
    border: 1px solid #1E3658;
    border-radius: 9px;
    padding: 14px 18px;
    margin-bottom: 12px;
}
.ac-card-title {
    font-size: 0.92rem;
    font-weight: 700;
    color: #F2F6FC;
    border-bottom: 1px solid #1A2D4A;
    padding-bottom: 7px;
    margin-bottom: 9px;
    display: flex;
    justify-content: space-between;
    align-items: center;
}
.ac-kv-row {
    display: flex;
    justify-content: space-between;
    padding: 5px 0;
    border-bottom: 1px dashed rgba(30, 54, 88, 0.55);
    font-size: 0.86rem;
}
.ac-kv-row:last-child { border-bottom: none; }
.ac-kv-key { color: #A7B5C8; }
.ac-kv-val { font-family: monospace; font-weight: 600; color: #F2F6FC; text-align: right; }

.ac-gap-box {
    background-color: #13243B;
    border: 1px dashed #8592A6;
    border-radius: 8px;
    padding: 10px 14px;
    margin-top: 8px;
    font-size: 0.80rem;
    color: #A7B5C8;
}

/* Remove link anchor icons on markdown headings */
h1 a, h2 a, h3 a, h4 a {
    display: none !important;
}
</style>
"""


def inject_theme() -> None:
    """Inject global AutoCore-CAN EV automotive workstation CSS."""
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


def render_sidebar_brand() -> None:
    """Render the persistent left-sidebar product brand header."""
    st.markdown(
        f"""
        <div class="ac-brand">
            <div class="ac-brand-icon">EV</div>
            <div>
                <div class="ac-brand-title">{PROJECT_NAME}</div>
                <div class="ac-brand-sub">ECU Workstation &middot; {PLATFORM_VERSION}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_nav_group(label: str) -> None:
    """Render a compact uppercase section label inside the sidebar."""
    st.markdown(f'<div class="ac-nav-group">{label}</div>', unsafe_allow_html=True)


def render_sidebar_connection_panel(
    esp32_state: str,
    stm32_state: str,
    can_state: str,
    transport_label: str,
) -> None:
    """Render compact connection status summary at the bottom of the sidebar."""
    def _col(val: str) -> str:
        u = val.upper()
        if any(k in u for k in ("VERIFIED", "RESPONDING", "ACTIVE")):
            return "#22C58B" if "SIM" not in u else "#F4B740"
        if any(k in u for k in ("DETECTED", "PARTIAL", "SIM")):
            return "#F4B740"
        if any(k in u for k in ("ERROR", "FAULT", "DISCONN")):
            return "#EF5350"
        return "#8592A6"

    st.markdown(
        f"""
        <div class="ac-side-conn">
            <div class="ac-side-conn-title">System Connection</div>
            <div class="ac-side-row"><span class="ac-side-k">ESP32</span><span class="ac-side-v" style="color:{_col(esp32_state)};">{esp32_state}</span></div>
            <div class="ac-side-row"><span class="ac-side-k">STM32</span><span class="ac-side-v" style="color:{_col(stm32_state)};">{stm32_state}</span></div>
            <div class="ac-side-row"><span class="ac-side-k">CAN Bus</span><span class="ac-side-v" style="color:{_col(can_state)};">{can_state}</span></div>
            <div class="ac-side-row"><span class="ac-side-k">Transport</span><span class="ac-side-v" style="color:#31C8D2;">{transport_label}</span></div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_top_header(
    mode: str,
    connected: bool,
    active_fault_mode: str,
    status_override: str | None = None,
    page_context: str = "01 System Overview",
    auto_detect: bool = True,
    transport_label: str = "SIMULATOR",
    can_bitrate_label: str = "500 kbps (SIM)",
) -> None:
    """Render compact global workstation top header bar."""
    is_sim = mode == MODE_SIMULATION
    if is_sim:
        mode_style = "background:rgba(244,183,64,0.14);border:1px solid #F4B740;color:#F4B740;"
        mode_text = "SIMULATION MODE — SYNTHETIC DATA"
    else:
        mode_style = "background:rgba(49,200,210,0.14);border:1px solid #31C8D2;color:#31C8D2;"
        mode_text = f"LIVE HARDWARE — {transport_label}"

    health_label = status_override if status_override else ("SIMULATOR ACTIVE" if (is_sim and connected) else "DISCONNECTED")
    u_lbl = health_label.upper()
    if "VERIFIED" in u_lbl:
        h_style = "background:rgba(34,197,139,0.14);border:1px solid #22C58B;color:#22C58B;"
    elif "SIMULATOR ACTIVE" in u_lbl or "PARTIAL" in u_lbl or "SERIAL OPEN" in u_lbl:
        h_style = "background:rgba(244,183,64,0.14);border:1px solid #F4B740;color:#F4B740;"
    else:
        h_style = "background:rgba(239,83,80,0.14);border:1px solid #EF5350;color:#EF5350;"

    auto_style = (
        "background:rgba(37,99,235,0.18);border:1px solid #2563EB;color:#93C5FD;"
        if auto_detect
        else "background:#13243B;border:1px solid #2A3F5F;color:#8592A6;"
    )
    bus_style = "background:#13243B;border:1px solid #2A3F5F;color:#A7B5C8;"

    st.markdown(
        f"""
        <div class="ac-topbar">
            <div class="ac-top-left">
                <span class="ac-top-title">{PROJECT_NAME}</span>
                <span class="ac-top-crumb">{page_context}</span>
            </div>
            <div class="ac-top-right">
                <span class="ac-pill" style="{mode_style}">{mode_text}</span>
                <span class="ac-pill" style="{auto_style}">AUTO-DETECT: {"ON" if auto_detect else "OFF"}</span>
                <span class="ac-pill" style="{bus_style}">CAN: {can_bitrate_label}</span>
                <span class="ac-pill" style="{h_style}">&#9679; {health_label}</span>
                <span class="ac-pill" style="{bus_style}">{time.strftime("%H:%M:%S")}</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpi_tile(label: str, value: str, subtitle: str = "", tone: str = "blue") -> None:
    """Render a consistent KPI status card (green, blue, cyan, indigo, amber, red, grey)."""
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
    badge_color: str = "#31C8D2",
) -> None:
    """Render a dark automotive engineering key-value card."""
    badge_html = (
        f'<span style="font-size:0.70rem;font-family:monospace;padding:2px 8px;'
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


def apply_dark_plotly_layout(fig: go.Figure, height: int = 210, y_title: str = "") -> go.Figure:
    """Apply consistent dark navy automotive chart styling."""
    fig.update_layout(
        height=height,
        margin=dict(l=38, r=14, t=12, b=30),
        paper_bgcolor="rgba(14, 27, 47, 0.0)",
        plot_bgcolor="rgba(7, 17, 31, 0.72)",
        font=dict(color="#A7B5C8", size=11),
        xaxis=dict(gridcolor="rgba(30, 54, 88, 0.45)", showline=False),
        yaxis=dict(title=y_title, gridcolor="rgba(30, 54, 88, 0.45)", showline=False),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    return fig