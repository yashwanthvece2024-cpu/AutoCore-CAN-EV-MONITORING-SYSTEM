"""AutoCore-CAN EV — Shared Industrial Automotive ECU Validation Shell."""

import importlib
import time
import streamlit as st

from communication.mock_transport import MockTransport
from communication.serial_transport import (
    SerialTransport,
    discover_serial_ports,
    select_preferred_serial_port,
)
from config.settings import MODE_SIMULATION, PROJECT_NAME, configure_logging
from core.event_manager import EventManager
from core.ui_theme import (
    inject_theme,
    render_nav_group,
    render_sidebar_brand,
    render_sidebar_connection_panel,
    render_top_header,
)
from database.repositories import AutoCoreRepository

logger = configure_logging()

st.set_page_config(
    page_title=f"{PROJECT_NAME} | ECU Validation Workstation",
    layout="wide",
    initial_sidebar_state="expanded",
)
inject_theme()

# Grouped navigation with crisp single-line labels and Markdown-safe geometric icons
NAV_GROUPS = [
    (
        "MONITORING",
        [
            ("01 — System Overview", "01  System Overview", "◫", "pages.overview"),
            ("02 — Live CAN Monitor", "02  Live CAN Monitor", "∿", "pages.can_monitor"),
            ("03 — BMS / VCU Monitoring", "03  BMS / VCU Monitor", "◈", "pages.bms_vcu"),
            ("04 — Hardware & Connection", "04  Hardware & Link", "⛓", "pages.hardware_connection"),
        ],
    ),
    (
        "VALIDATION & DIAGNOSTICS",
        [
            ("05 — Fault Injection & Verification", "05  Fault Injection", "⚡", "pages.fault_testing"),
            ("06 — DTC Manager", "06  DTC Manager", "⚑", "pages.dtc_manager"),
            ("07 — Diagnostic Console", "07  Diagnostic Console", "⌘", "pages.diagnostic_console"),
        ],
    ),
    (
        "ANALYSIS & REPORTS",
        [
            ("08 — ML Anomaly Analysis", "08  ML Anomaly Analysis", "◎", "pages.ml_anomaly"),
            ("09 — Guided ECU Testing", "09  Guided Testing", "✓", "pages.guided_testing"),
            ("10 — Test Reports", "10  Test Reports", "▤", "pages.test_reports"),
        ],
    ),
]

PAGE_MAP = {
    page_id: mod_path
    for _, items in NAV_GROUPS
    for page_id, _, _, mod_path in items
}
DEFAULT_PAGE = "01 — System Overview"


def _init_session_state() -> None:
    if "repo" not in st.session_state:
        st.session_state.repo = AutoCoreRepository()
    if "event_manager" not in st.session_state:
        st.session_state.event_manager = EventManager(MockTransport(seed=42))
    if "run_id" not in st.session_state:
        st.session_state.run_id = None
    if "auto_stream" not in st.session_state:
        st.session_state.auto_stream = False
    if "auto_detect" not in st.session_state:
        st.session_state.auto_detect = True
    if "ov_autodetect" not in st.session_state:
        st.session_state.ov_autodetect = st.session_state.auto_detect
    if "auto_connect_retry_at" not in st.session_state:
        st.session_state.auto_connect_retry_at = 0.0
    if "selected_page" not in st.session_state or st.session_state.selected_page not in PAGE_MAP:
        st.session_state.selected_page = DEFAULT_PAGE
    if "baseline_notice" not in st.session_state:
        st.session_state.baseline_notice = None


def _request_autopoll_widget_sync() -> None:
    """Request a safe sync of the sidebar toggle on the next full app run."""
    st.session_state["_sync_autopoll_widget"] = True


def _apply_autopoll_widget_sync() -> None:
    """Apply programmatic polling changes before the sidebar widget is created."""
    if st.session_state.get("_sync_autopoll_widget", False):
        st.session_state["sb_autopoll"] = bool(st.session_state.get("auto_stream", False))
        st.session_state["_sync_autopoll_widget"] = False


def _execute_tick(em: EventManager, repo: AutoCoreRepository, count: int = 1) -> None:
    """Poll active transport and persist newly received frames and DTC events."""
    run_id = st.session_state.run_id
    for _ in range(count):
        if not em.transport.is_connected():
            if not st.session_state.get("auto_detect", False):
                st.session_state.auto_stream = False
                _request_autopoll_widget_sync()
            break
        batch = em.tick()
        if batch.frames:
            repo.log_can_frames(batch.frames, run_id=run_id)
        # Avoid rewriting every historical DTC on every live telemetry refresh.
        for dtc in batch.dtc_events:
            repo.upsert_dtc(dtc, run_id=run_id)


def _start_hardware_run(repo: AutoCoreRepository, port: str, baudrate: int) -> None:
    """Start a fresh run record after an automatic or manual hardware connection."""
    old_run = st.session_state.get("run_id")
    if old_run is not None:
        try:
            repo.end_test_run(old_run)
        except Exception:
            logger.exception("Could not close previous test run %s", old_run)
    st.session_state.run_id = repo.start_test_run(
        data_source="HARDWARE",
        notes=f"Live Hardware {port} @ {baudrate}",
    )


def _attempt_auto_hardware_connection(em: EventManager, repo: AutoCoreRepository) -> bool:
    """Connect/reconnect to the best USB-UART candidate; Bluetooth COM ports are ignored."""
    if not st.session_state.get("auto_detect", False):
        return False
    if isinstance(em.transport, SerialTransport) and em.transport.is_connected():
        return False

    now = time.monotonic()
    retry_at = float(st.session_state.get("auto_connect_retry_at", 0.0))
    if now < retry_at:
        return False

    ports = discover_serial_ports()
    current_port = em.transport.port if isinstance(em.transport, SerialTransport) else None
    candidate = select_preferred_serial_port(ports, preferred=current_port)
    if candidate is None:
        return False

    st.session_state.auto_connect_retry_at = now + 4.0
    if isinstance(em.transport, SerialTransport):
        transport = em.transport
        transport.port = candidate.device
    else:
        em.switch_transport(SerialTransport(port=candidate.device))
        transport = em.transport

    if not transport.connect():
        logger.warning("Automatic ESP32 connection to %s failed", candidate.device)
        return False

    if hasattr(em, "reset_session_state"):
        em.reset_session_state()
    _start_hardware_run(repo, candidate.device, transport.baudrate)
    st.session_state.auto_stream = True
    _request_autopoll_widget_sync()
    st.session_state.auto_connect_retry_at = now + 4.0
    logger.info("Auto-connected ESP32 on %s", candidate.device)
    return True


def _compute_connection_summary(em: EventManager) -> dict:
    """Compute strictly truthful device & transport states for header and sidebar."""
    ports = discover_serial_ports()
    is_hw = isinstance(em.transport, SerialTransport)
    connected = em.transport.is_connected()

    if not is_hw:
        return {
            "esp32": "SIMULATED" if connected else "IDLE (SIM)",
            "stm32": (em.latest_vcu.state.name if (connected and em.latest_vcu) else "IDLE (SIM)"),
            "can": "SIM 500k" if connected else "OFFLINE",
            "transport": "SIMULATOR",
            "bitrate": "500 kbps (SIM)",
            "health": "SIMULATOR ACTIVE" if connected else "SIMULATOR IDLE",
            "ports": ports,
        }

    if not connected:
        return {
            "esp32": "DISCONNECTED",
            "stm32": "NOT RESPONDING",
            "can": "UNAVAILABLE",
            "transport": "USB SERIAL",
            "bitrate": "UNVERIFIED",
            "health": "HARDWARE DISCONNECTED",
            "ports": ports,
        }

    if em.transport.is_end_to_end_verified():
        return {
            "esp32": "VERIFIED",
            "stm32": "VERIFIED (0x181)",
            "can": "ACTIVE 500k",
            "transport": f"USB ({em.transport.port})",
            "bitrate": "500 kbps (FW CONFIG)",
            "health": "CAN PATH VERIFIED (SUMMARY)",
            "ports": ports,
        }

    esp_lbl = "VERIFIED" if em.transport.esp32_firmware_id else "DETECTED"
    stm_lbl = "RESPONDING" if em.transport.stm32_responding else "NOT RESPONDING"
    can_lbl = "ACTIVE (SUMMARY)" if em.transport.can_initialized else "NO ACTIVITY"
    return {
        "esp32": esp_lbl,
        "stm32": stm_lbl,
        "can": can_lbl,
        "transport": f"USB ({em.transport.port})",
        "bitrate": "500 kbps (FW CONFIG)" if em.transport.can_initialized else "UNVERIFIED",
        "health": "PARTIAL CONNECTION",
        "ports": ports,
    }


_init_session_state()
em: EventManager = st.session_state.event_manager
repo: AutoCoreRepository = st.session_state.repo

# Make AUTO-DETECT functional on startup, navigation reruns and hardware recovery.
_attempt_auto_hardware_connection(em, repo)
_apply_autopoll_widget_sync()
conn_info = _compute_connection_summary(em)

# =============================================================================
# PERSISTENT LEFT SIDEBAR (Grouped Industrial Nav + Lower Connection Panel)
# =============================================================================
with st.sidebar:
    render_sidebar_brand()

    for group_name, items in NAV_GROUPS:
        render_nav_group(group_name)
        for page_id, short_label, icon, _ in items:
            is_active = st.session_state.selected_page == page_id
            if st.button(
                f"{icon}  {short_label}",
                key=f"nav_{page_id}",
                type="primary" if is_active else "secondary",
                use_container_width=True,
            ):
                st.session_state.selected_page = page_id
                st.rerun()

    render_sidebar_connection_panel(
        esp32_state=conn_info["esp32"],
        stm32_state=conn_info["stm32"],
        can_state=conn_info["can"],
        transport_label=conn_info["transport"],
    )

    connected = em.transport.is_connected()
    is_sim = em.transport.mode == MODE_SIMULATION
    c1, c2 = st.columns(2)
    with c1:
        if is_sim:
            if st.button("Start Sim", use_container_width=True, disabled=connected, key="sb_start_sim"):
                st.session_state.auto_detect = False
                st.session_state.ov_autodetect = False
                if em.transport.connect():
                    st.session_state.run_id = repo.start_test_run(
                        data_source=em.transport.mode,
                        notes="Simulation workstation session",
                    )
                    _execute_tick(em, repo, count=3)
                    st.session_state.auto_stream = True
                    _request_autopoll_widget_sync()
                    st.rerun()
        else:
            if st.button("Reconnect", use_container_width=True, disabled=connected or not em.transport.port, key="sb_reconn"):
                if em.transport.connect():
                    st.session_state.auto_detect = True
                    st.session_state.ov_autodetect = True
                    _start_hardware_run(repo, em.transport.port, em.transport.baudrate)
                    st.session_state.auto_stream = True
                    _request_autopoll_widget_sync()
                    st.rerun()
    with c2:
        if st.button("Disconnect", use_container_width=True, disabled=not connected, key="sb_disc"):
            st.session_state.auto_stream = False
            _request_autopoll_widget_sync()
            st.session_state.auto_detect = False
            st.session_state.ov_autodetect = False
            em.transport.disconnect()
            if st.session_state.run_id is not None:
                repo.end_test_run(st.session_state.run_id)
                st.session_state.run_id = None
            st.rerun()

    st.session_state.auto_stream = st.toggle(
        "Live Updates (1.0 s)",
        value=st.session_state.auto_stream,
        disabled=not connected,
        key="sb_autopoll",
    )

# =============================================================================
# GLOBAL TOP HEADER BAR (No longer covered by Streamlit Deploy bar)
# =============================================================================
render_top_header(
    mode=em.transport.mode,
    connected=em.transport.is_connected(),
    active_fault_mode=em.active_fault_mode,
    status_override=conn_info["health"],
    page_context=st.session_state.selected_page,
    auto_detect=st.session_state.auto_detect,
    transport_label=conn_info["transport"],
    can_bitrate_label=conn_info["bitrate"],
)


def _render_active_page() -> None:
    mod_path = PAGE_MAP[st.session_state.selected_page]
    try:
        mod = importlib.import_module(mod_path)
        mod.render(em, repo)
    except ModuleNotFoundError as exc:
        st.markdown(f"### {st.session_state.selected_page}")
        st.error(f"Module `{mod_path}` not found (`{exc}`).")


# Lightweight watcher reconnects a returned ESP32 without requiring a manual page change.
if st.session_state.auto_detect and not em.transport.is_connected():
    @st.fragment(run_every=3.0)
    def _auto_reconnect_watch() -> None:
        if _attempt_auto_hardware_connection(em, repo):
            st.rerun()

    _auto_reconnect_watch()

if st.session_state.auto_stream and em.transport.is_connected():
    # The former 0.5 s fragment rebuilt every chart/table/card twice per second.
    # A 1 s refresh keeps the dashboard live while halving full-page rerenders.
    @st.fragment(run_every=1.0)
    def _live_view() -> None:
        if not em.transport.is_connected() and st.session_state.get("auto_detect", False):
            _attempt_auto_hardware_connection(em, repo)
        if not em.transport.is_connected():
            # A fragment cannot refresh the persistent sidebar/header. Promote a
            # disconnect to a full rerun so all connection indicators stay in sync.
            st.rerun()
        _execute_tick(em, repo, count=1)
        _render_active_page()

    _live_view()
else:
    _render_active_page()