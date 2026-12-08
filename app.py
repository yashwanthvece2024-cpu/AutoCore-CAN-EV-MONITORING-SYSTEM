"""AutoCore-CAN EV — Phase 0 Bootable Engineering Workstation Shell."""

import streamlit as st
from config.settings import (
    APP_VERSION,
    PROJECT_NAME,
    PROJECT_TITLE,
    SIMULATION_BANNER,
    configure_logging,
)

logger = configure_logging()

st.set_page_config(
    page_title=f"{PROJECT_NAME} | Validation Workstation",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Automotive engineering dark styling
st.markdown(
    """
    <style>
    .stApp { background-color: #0E141B; color: #E6EDF3; }
    .sim-banner {
        background-color: #1B2838;
        border-left: 4px solid #F59E0B;
        padding: 10px 14px;
        border-radius: 4px;
        font-family: monospace;
        font-weight: 600;
        color: #FCD34D;
        margin-bottom: 16px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    f'<div class="sim-banner">{SIMULATION_BANNER} — PHASE 0 FOUNDATION</div>',
    unsafe_allow_html=True,
)
st.title(PROJECT_NAME)
st.caption(f"{PROJECT_TITLE} | v{APP_VERSION}")

st.divider()

col1, col2, col3 = st.columns(3)
col1.metric("Environment Status", "READY")
col2.metric("CAN Protocol Spec", "0x180 / 0x181 / 0x182")
col3.metric("Active Phase", "Phase 0 → Phase 1")

st.info(
    "Foundation modules (`config`, `core.models`, `communication.can_decoder`, "
    "`communication.transport_base`) are verified. Next milestone: implement "
    "`simulation/` (BMS, VCU, Fault Generator) and `MockTransport`."
)