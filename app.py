"""AutoCore-CAN EV — Automotive ECU-in-the-Loop Validation Workstation."""

import streamlit as st

from communication.mock_transport import MockTransport
from config.can_protocol import FAULT_MODES
from config.settings import (
    MODE_HARDWARE,
    MODE_SIMULATION,
    PROJECT_NAME,
    configure_logging,
)
from core.event_manager import EventManager
from core.ui_theme import inject_theme, render_top_header
from database.repositories import AutoCoreRepository
from pages import bms_vcu, can_monitor, fault_testing, overview

logger = configure_logging()

st.set_page_config(
    page_title=f"{PROJECT_NAME} | Validation Workstation",
    layout="wide",
    initial_sidebar_state="expanded",
)
inject_theme()


def _init_session_state() -> None:
    if "repo" not in st.session_state:
        st.session_state.repo = AutoCoreRepository()
    if "event_manager" not in st.session_state:
        st.session_state.event_manager = EventManager(MockTransport(seed=42))
    if "run_id" not in st.session_state:
        st.session_state.run_id = None
    if "auto_stream" not in st.session_state:
        st.session_state.auto_stream = False


def _execute_tick(em: EventManager, repo: AutoCoreRepository, count: int = 1) -> None:
    """Advance transport by `count` cycles and persist frames/DTCs to SQLite."""
    run_id = st.session_state.run_id
    for _ in range(count):
        batch = em.tick()
        if batch.frames:
            repo.log_can_frames(batch.frames, run_id=run_id)
        for dtc in em.dtc_manager.get_all_dtcs():
            repo.upsert_dtc(dtc, run_id=run_id)


_init_session_state()
em: EventManager = st.session_state.event_manager
repo: AutoCoreRepository = st.session_state.repo

with st.sidebar:
    st.markdown(f"### {PROJECT_NAME}")
    st.caption("ECU Validation Workstation")
    st.divider()

    PAGES = [
        "1. System Overview",
        "2. Live CAN Monitor",
        "3. BMS & VCU Monitoring",
        "4. Fault Injection & Validation",
        "5. DTC Manager",
        "6. Diagnostic Console (UDS)",
        "7. ML Anomaly Analysis",
        "8. Guided Testing",
        "9. Test Results & Reports",
    ]
    selected_page = st.radio("Navigation", options=PAGES, index=0)

    st.divider()
    selected_mode = st.radio(
        "Communication Mode",
        options=[MODE_SIMULATION, MODE_HARDWARE],
        index=0,
    )
    if selected_mode == MODE_HARDWARE:
        st.warning("LIVE HARDWARE mode (`SerialTransport`) is scheduled for Phase 5.")

    connected = em.transport.is_connected()
    c_conn, c_disc = st.columns(2)
    with c_conn:
        if st.button("Connect", use_container_width=True, type="primary", disabled=connected):
            if em.transport.connect():
                st.session_state.run_id = repo.start_test_run(
                    data_source=em.transport.mode,
                    notes="Interactive workstation session",
                )
                _execute_tick(em, repo, count=2)
                st.rerun()
    with c_disc:
        if st.button("Disconnect", use_container_width=True, disabled=not connected):
            st.session_state.auto_stream = False
            em.transport.disconnect()
            if st.session_state.run_id is not None:
                repo.end_test_run(st.session_state.run_id)
                st.session_state.run_id = None
            st.rerun()

    st.markdown("**Stream Controls**")
    s1, s2 = st.columns(2)
    with s1:
        if st.button("Step (1x)", use_container_width=True, disabled=not connected):
            _execute_tick(em, repo, count=1)
            st.rerun()
    with s2:
        if st.button("Burst (5x)", use_container_width=True, disabled=not connected):
            _execute_tick(em, repo, count=5)
            st.rerun()

    st.session_state.auto_stream = st.toggle(
        "Auto-Stream (0.5 s)",
        value=st.session_state.auto_stream,
        disabled=not connected,
    )

    current_idx = FAULT_MODES.index(em.active_fault_mode) if em.active_fault_mode in FAULT_MODES else 0
    chosen_fault = st.selectbox(
        "Quick Fault Mode",
        options=list(FAULT_MODES),
        index=current_idx,
        disabled=not connected,
    )
    if connected and chosen_fault != em.active_fault_mode:
        em.set_fault_mode(chosen_fault)

render_top_header(
    mode=em.transport.mode,
    connected=em.transport.is_connected(),
    active_fault_mode=em.active_fault_mode,
)


def _render_active_page() -> None:
    if selected_page == "1. System Overview":
        overview.render(em, repo)
    elif selected_page == "2. Live CAN Monitor":
        can_monitor.render(em, repo)
    elif selected_page == "3. BMS & VCU Monitoring":
        bms_vcu.render(em, repo)
    elif selected_page == "4. Fault Injection & Validation":
        fault_testing.render(em, repo)
    else:
        st.markdown(f"### {selected_page}")
        st.info(
            f"**{selected_page}** is marked `NOT IMPLEMENTED` and will be built "
            "next using the same Showcase-4 visual layout."
        )


if st.session_state.auto_stream and em.transport.is_connected():
    @st.fragment(run_every=0.5)
    def _live_view() -> None:
        _execute_tick(em, repo, count=1)
        _render_active_page()

    _live_view()
else:
    _render_active_page()