"""PAGE 04 — Hardware & Connection Workstation (SVG Chip Flow + 8-Step Gate)."""

from datetime import datetime
from html import escape
from textwrap import dedent
from typing import Any, Dict, List
import streamlit as st
import streamlit.components.v1 as components

from communication.mock_transport import MockTransport
from communication.serial_transport import (
    SerialTransport,
    discover_serial_ports,
    select_preferred_serial_port,
)
from config.settings import MODE_HARDWARE, SERIAL_PROTOCOL_VERSION
from core.event_manager import EventManager
from core.ui_theme import render_kv_card
from database.repositories import AutoCoreRepository

WIRING_ROWS = [
    ("3.3V", "3V3", "3V3", "VCC (3.3V)", "Logic Power Reference (NO 5V)"),
    ("GND", "GND", "GND", "GND", "Mandatory Common Ground"),
    ("CAN_TX", "[VERIFY TWAI TX]", "[VERIFY PA12/PB9]", "CTX / D", "Transmit Signal (Direct 3.3V)"),
    ("CAN_RX", "[VERIFY TWAI RX]", "[VERIFY PA11/PB8]", "CRX / R", "Receive Signal (Direct 3.3V)"),
    ("CAN_H", "—", "—", "CANH", "Bus High + 120 Ω End Term"),
    ("CAN_L", "—", "—", "CANL", "Bus Low + 120 Ω End Term"),
]


def _fmt_ts(ts: float | None) -> str:
    if ts is None:
        return "None"
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3]


def _build_eight_gates(em: EventManager, ports: list, is_hw: bool) -> List[Dict[str, Any]]:
    """Use the transport's single source of truth for live hardware gates."""
    if is_hw:
        return em.transport.get_link_verification_steps()

    return [
        {"step": 1, "name": "USB Device Discovery", "passed": len(ports) > 0, "detail": f"{len(ports)} physical port(s) detected"},
        {"step": 2, "name": "ESP32 Serial Port Open", "passed": False, "detail": "Simulation Mode active (no serial port open)"},
        {"step": 3, "name": "ESP32 Summary Telemetry", "passed": False, "detail": "Requires Live Hardware summary telemetry"},
        {"step": 4, "name": "Serial Protocol v1.0 Check", "passed": False, "detail": f"Requires Live Hardware protocol v{SERIAL_PROTOCOL_VERSION}"},
        {"step": 5, "name": "CAN TX Success Evidence", "passed": False, "detail": "Simulated CAN only; no physical TX evidence"},
        {"step": 6, "name": "BMS Telemetry (0x180)", "passed": False, "detail": "Simulated BMS telemetry only"},
        {"step": 7, "name": "STM32 VCU Response (0x181)", "passed": False, "detail": "Simulated VCU response only"},
        {"step": 8, "name": "End-to-End CAN Path (Summary Evidence)", "passed": False, "detail": "Switch to Live Hardware to verify the physical bench"},
    ]

def _led_pill(active: bool, sim: bool = False, dots: int = 2) -> str:
    col = "#22C58B" if (active and not sim) else ("#F4B740" if (active and sim) else "#475569")
    dot_html = "".join(
        f'<span style="width:7px;height:7px;border-radius:50%;background:{col};display:inline-block;'
        f'box-shadow:{"0 0 6px " + col if active else "none"};"></span>'
        for _ in range(dots)
    )
    return (
        f'<div style="display:inline-flex;gap:4px;align-items:center;background:#07111F;'
        f'border:1px solid #1E3658;border-radius:5px;padding:4px 8px;margin-top:6px;">{dot_html}</div>'
    )


def _render_topology_card(
    usb_ok: bool,
    esp_ok: bool,
    can_ok: bool,
    stm_ok: bool,
    baud: int,
    port_name: str,
    is_hw: bool,
    status_badge: str,
) -> None:
    """Render the SVG chip-and-bus Bidirectional Hardware & CAN Bus Topology."""
    sim_mode = not is_hw
    c_usb = "#22C58B" if (is_hw and usb_ok) else ("#F4B740" if (sim_mode and can_ok) else "#475569")
    c_esp = "#22C58B" if (is_hw and esp_ok) else ("#F4B740" if ((is_hw and usb_ok) or (sim_mode and can_ok)) else "#475569")
    c_can = "#22C58B" if (is_hw and can_ok) else ("#F4B740" if (sim_mode and can_ok) else "#475569")
    c_stm = "#22C58B" if (is_hw and stm_ok) else ("#F4B740" if (sim_mode and stm_ok) else "#475569")
    badge_col = "#22C58B" if (is_hw and usb_ok and esp_ok and can_ok and stm_ok) else ("#F4B740" if (can_ok or usb_ok) else "#8592A6")

    usb_sub = f"({port_name or 'USB'})<br/>({baud // 1000}k)" if is_hw else "(USB Serial)<br/>(Simulated)"

    svg_laptop = (
        '<svg width="42" height="34" viewBox="0 0 42 34" fill="none">'
        '<rect x="6" y="4" width="30" height="20" rx="2.5" stroke="#94A3B8" stroke-width="2"/>'
        '<rect x="9" y="7" width="24" height="14" rx="1" fill="#13243B"/>'
        '<path d="M2 28H40" stroke="#94A3B8" stroke-width="2.4" stroke-linecap="round"/>'
        '</svg>'
    )
    svg_mcu = (
        '<svg width="38" height="38" viewBox="0 0 38 38" fill="none">'
        '<rect x="9" y="9" width="20" height="20" rx="2.5" stroke="#94A3B8" stroke-width="2"/>'
        '<rect x="14" y="14" width="10" height="10" rx="1.2" fill="#132847" stroke="#31C8D2" stroke-width="1.4"/>'
        '<path d="M13 4V9M19 4V9M25 4V9M13 29V34M19 29V34M25 29V34'
        'M4 13H9M4 19H9M4 25H9M29 13H34M29 19H34M29 25H34" '
        'stroke="#64748B" stroke-width="1.8" stroke-linecap="round"/>'
        '</svg>'
    )
    svg_ic = (
        '<svg width="34" height="38" viewBox="0 0 34 38" fill="none">'
        '<rect x="9" y="5" width="16" height="28" rx="2.5" stroke="#94A3B8" stroke-width="2"/>'
        '<path d="M4 10H9M4 16H9M4 22H9M4 28H9M25 10H30M25 16H30M25 22H30M25 28H30" '
        'stroke="#64748B" stroke-width="1.8" stroke-linecap="round"/>'
        '</svg>'
    )
    svg_resistor_bus = f"""
    <svg width="100%" height="52" viewBox="0 0 210 52" fill="none" preserveAspectRatio="none">
      <line x1="2" y1="12" x2="208" y2="12" stroke="{c_can}" stroke-width="2.2"/>
      <line x1="2" y1="40" x2="208" y2="40" stroke="{c_can}" stroke-width="2.2"/>
      <polyline points="18,12 18,17 13,20 23,24 13,28 23,32 18,35 18,40" stroke="#31C8D2" stroke-width="1.8" fill="none"/>
      <polyline points="192,12 192,17 187,20 197,24 187,28 197,32 192,35 192,40" stroke="#31C8D2" stroke-width="1.8" fill="none"/>
      <line x1="78" y1="22" x2="132" y2="22" stroke="#31C8D2" stroke-width="2"/>
      <polyline points="126,18 133,22 126,26" stroke="#31C8D2" stroke-width="2" fill="none"/>
      <line x1="78" y1="30" x2="132" y2="30" stroke="#31C8D2" stroke-width="2"/>
      <polyline points="84,26 77,30 84,34" stroke="#31C8D2" stroke-width="2" fill="none"/>
    </svg>
    """

    html_doc = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
        body {{ background: transparent; color: #F2F6FC; overflow: hidden; }}
        .card {{
          background: linear-gradient(180deg, #0E1B2F 0%, #0A1526 100%);
          border: 1px solid #1E3658;
          border-radius: 10px;
          padding: 14px 18px;
        }}
        .header {{
          display: flex;
          justify-content: space-between;
          align-items: center;
          padding-bottom: 10px;
          margin-bottom: 12px;
          border-bottom: 1px solid #1A2D4A;
        }}
        .title {{ font-size: 15px; font-weight: 700; color: #F2F6FC; }}
        .badge {{
          font-family: monospace; font-size: 11px; font-weight: 700;
          padding: 3px 10px; border-radius: 5px;
          border: 1px solid {badge_col}; color: {badge_col};
          background: rgba(15, 29, 52, 0.7);
        }}
        .row {{
          display: flex; align-items: center; justify-content: space-between; gap: 10px;
        }}
        .node {{
          background: #0B1628; border: 1px solid #2A4365; border-radius: 9px;
          padding: 12px 10px; text-align: center; flex: 1; min-width: 115px;
        }}
        .node-title {{ font-size: 12.5px; font-weight: 700; color: #F2F6FC; margin-bottom: 7px; }}
        .node-sub {{ font-size: 11.5px; font-weight: 600; color: #CBD5E1; margin-top: 6px; }}
        .node-meta {{ font-size: 10.5px; color: #8592A6; margin-top: 2px; font-family: monospace; }}
        .link {{
          text-align: center; min-width: 68px; font-family: monospace;
        }}
        .link-title {{ font-size: 11px; font-weight: 700; color: #CBD5E1; }}
        .link-sub {{ font-size: 10px; color: #8592A6; line-height: 1.25; }}
        .arrow {{ font-size: 18px; line-height: 1; margin: 3px 0; }}
        .bus {{ flex: 1.25; min-width: 185px; text-align: center; font-family: monospace; }}
        .bus-labels {{ display: flex; justify-content: space-between; font-size: 10px; color: #94A3B8; padding: 0 2px; }}
      </style>
    </head>
    <body>
      <div class="card">
        <div class="header">
          <div class="title">Bidirectional Hardware &amp; CAN Bus Topology</div>
          <div class="badge">{status_badge}</div>
        </div>
        <div class="row">
          <div class="node" style="border-color:#31C8D2;">
            <div class="node-title">Laptop Workstation</div>
            {svg_laptop}
            <div class="node-sub">Validation Workstation</div>
            <div class="node-meta">(Python Dashboard)</div>
          </div>

          <div class="link">
            <div class="link-title">USB Serial</div>
            <div class="link-sub">{usb_sub}</div>
            <div class="arrow" style="color:{c_usb};">&#8596;</div>
            {_led_pill(usb_ok or (sim_mode and can_ok), sim=sim_mode, dots=2)}
          </div>

          <div class="node" style="border-color:{c_esp};">
            <div class="node-title">ESP32-D0WD-V3</div>
            {svg_mcu}
            <div class="node-sub">BMS Emulator (0x180)</div>
            <div class="node-meta">TX: 100 ms &middot; V, I, SOC</div>
          </div>

          <div class="link">
            <div class="link-title">TWAI 3.3V</div>
            <div class="link-sub">(Direct, No SPI)</div>
            <div class="arrow" style="color:{c_can};">&#8596;</div>
            {_led_pill(can_ok, sim=sim_mode, dots=2)}
          </div>

          <div class="node" style="border-color:{c_can};flex:0.85;">
            <div class="node-title">SN65HVD230</div>
            {svg_ic}
            <div class="node-sub">CAN Transceiver</div>
            <div class="node-meta">(BMS Node)</div>
          </div>

          <div class="bus">
            <div style="font-size:11.5px;font-weight:700;color:#F2F6FC;">500 kbps CAN 2.0 Bus</div>
            <div style="font-size:10px;color:#8592A6;margin-bottom:4px;">(120 &#937; Both Ends + Common GND)</div>
            <div class="bus-labels"><span>CAN_H</span><span>CAN_H</span></div>
            {svg_resistor_bus}
            <div class="bus-labels"><span>CAN_L</span><span>CAN_L</span></div>
            {_led_pill(can_ok and stm_ok, sim=sim_mode, dots=4)}
          </div>

          <div class="node" style="border-color:{c_stm};flex:0.85;">
            <div class="node-title">SN65HVD230</div>
            {svg_ic}
            <div class="node-sub">CAN Transceiver</div>
            <div class="node-meta">(VCU Node)</div>
          </div>

          <div class="link">
            <div class="link-title">bxCAN 3.3V</div>
            <div class="link-sub">[VERIFY Pins]</div>
            <div class="arrow" style="color:{c_stm};">&#8596;</div>
            {_led_pill(stm_ok, sim=sim_mode, dots=2)}
          </div>

          <div class="node" style="border-color:{c_stm};">
            <div class="node-title">STM32F103</div>
            {svg_mcu}
            <div class="node-sub">VCU ECU (0x181)</div>
            <div class="node-meta">RX 0x180 &middot; Safe-State</div>
          </div>
        </div>
      </div>
    </body>
    </html>
    """
    components.html(html_doc, height=225, scrolling=False)


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render PAGE 04 — Hardware & Connection Workstation."""
    st.markdown(
        '<div style="font-size:0.74rem;color:#8592A6;margin-bottom:2px;">'
        'ECU-in-the-Loop Validation Workstation / <span style="color:#A7B5C8;">Hardware &amp; Connection</span></div>'
        '<div style="font-size:1.35rem;font-weight:700;color:#F2F6FC;margin-bottom:6px;">04. Hardware &amp; Connection Workstation</div>',
        unsafe_allow_html=True,
    )

    ports = discover_serial_ports()
    is_hw = isinstance(em.transport, SerialTransport)
    connected = em.transport.is_connected()

    if is_hw:
        usb_ok = connected
        esp_ok = getattr(em.transport, "esp32_firmware_id", None) is not None
        can_ok = bool(getattr(em.transport, "can_initialized", False))
        stm_ok = bool(getattr(em.transport, "stm32_responding", False))
        status_label = em.transport.get_link_status_label()
        cur_baud = int(getattr(em.transport, "baudrate", 115200))
        cur_port = getattr(em.transport, "port", "")
    else:
        usb_ok = False
        esp_ok = False
        can_ok = connected
        stm_ok = connected and em.latest_vcu is not None
        status_label = "SIMULATION ACTIVE" if connected else "SIMULATION IDLE"
        cur_baud = 115200
        cur_port = ""

    _render_topology_card(
        usb_ok=usb_ok,
        esp_ok=esp_ok,
        can_ok=can_ok,
        stm_ok=stm_ok,
        baud=cur_baud,
        port_name=cur_port,
        is_hw=is_hw,
        status_badge=f"{em.transport.mode} • {status_label}",
    )

    disc_reason = getattr(em.transport, "last_disconnect_reason", None) if is_hw else None
    if is_hw and not connected and disc_reason:
        st.error(
            f"**Hardware Disconnected:** `{disc_reason}`. No synthetic fallback is active. "
            "Reconnect USB and click **Connect**, or switch deliberately to **SIMULATION**."
        )

    col_left, col_right = st.columns([1.02, 1.0], gap="medium")

    with col_left:
        st.markdown(
            '<div class="ac-card" style="padding:12px 16px;margin-bottom:6px;">'
            '<div class="ac-card-title" style="margin-bottom:0;border-bottom:none;padding-bottom:0;">'
            '<span>8-Step Link Verification Checklist</span>'
            f'<span style="font-size:0.70rem;font-family:monospace;color:#31C8D2;">{status_label}</span>'
            '</div></div>',
            unsafe_allow_html=True,
        )

        port_labels = [f"{p.device} — {p.description}" for p in ports]
        c_port, c_baud, c_conn, c_disc, c_scan = st.columns([2.2, 1.0, 0.95, 1.05, 0.6], gap="small")
        with c_port:
            default_idx = 0
            preferred = select_preferred_serial_port(ports, preferred=cur_port or None)
            if ports and preferred is not None:
                default_idx = next(
                    (idx for idx, item in enumerate(ports) if item.device == preferred.device),
                    0,
                )
            elif ports and cur_port:
                for idx, p in enumerate(ports):
                    if p.device == cur_port:
                        default_idx = idx
                        break
            chosen_label = st.selectbox(
                "Port",
                options=port_labels if port_labels else ["No COM ports detected"],
                index=default_idx,
                disabled=(not is_hw) or connected,
                label_visibility="collapsed",
                key="hw4_port",
            )
        with c_baud:
            chosen_baud = st.selectbox(
                "Baud",
                options=[115200, 230400, 460800, 921600],
                index=0,
                disabled=(not is_hw) or connected,
                label_visibility="collapsed",
                key="hw4_baud",
            )
        chosen_device = ports[port_labels.index(chosen_label)].device if ports else ""

        with c_conn:
            if is_hw:
                if st.button("Connect", type="primary", use_container_width=True, disabled=connected or not ports, key="hw4_conn"):
                    em.transport.port = chosen_device
                    em.transport.baudrate = int(chosen_baud)
                    if em.transport.connect():
                        st.session_state.auto_detect = True
                        st.session_state.ov_autodetect = True
                        if hasattr(em, "reset_session_state"):
                            em.reset_session_state()
                        else:
                            em.clear_logs()
                        st.session_state.run_id = repo.start_test_run(
                            data_source=MODE_HARDWARE,
                            notes=f"Live Hardware {chosen_device} @ {chosen_baud}",
                        )
                        st.session_state.auto_stream = True
                        st.session_state["_sync_autopoll_widget"] = True
                    st.rerun()
            else:
                if st.button("Connect", type="primary", use_container_width=True, disabled=connected, key="hw4_sim_conn"):
                    if em.transport.connect():
                        st.session_state.run_id = repo.start_test_run(
                            data_source=em.transport.mode,
                            notes="Simulation started from Page 04",
                        )
                        for _ in range(3):
                            batch = em.tick()
                            if batch.frames:
                                repo.log_can_frames(batch.frames, run_id=st.session_state.run_id)
                        st.session_state.auto_stream = True
                        st.session_state["_sync_autopoll_widget"] = True
                    st.rerun()

        with c_disc:
            if st.button("Disconnect", use_container_width=True, disabled=not connected, key="hw4_disc"):
                st.session_state.auto_stream = False
                st.session_state["_sync_autopoll_widget"] = True
                st.session_state.auto_detect = False
                st.session_state.ov_autodetect = False
                em.transport.disconnect()
                if st.session_state.run_id is not None:
                    repo.end_test_run(st.session_state.run_id)
                    st.session_state.run_id = None
                st.rerun()

        with c_scan:
            if st.button("↻", help="Rescan USB Serial COM Ports", use_container_width=True, disabled=connected, key="hw4_scan"):
                discover_serial_ports(force_refresh=True)
                st.rerun()

        m_lbl, m_sim, m_hw, m_reid = st.columns([0.55, 1.35, 1.25, 0.95], gap="small")
        with m_lbl:
            st.markdown('<div style="padding-top:7px;font-size:0.78rem;color:#94A3B8;font-weight:600;">Mode:</div>', unsafe_allow_html=True)
        with m_sim:
            if st.button(
                "SIMULATION (Active)" if not is_hw else "SIMULATION",
                type="primary" if not is_hw else "secondary",
                use_container_width=True,
                key="hw4_mode_sim",
            ):
                if is_hw:
                    st.session_state.auto_stream = False
                    st.session_state["_sync_autopoll_widget"] = True
                    st.session_state.auto_detect = False
                    st.session_state.ov_autodetect = False
                    em.switch_transport(MockTransport(seed=42))
                    st.rerun()
        with m_hw:
            if st.button(
                "LIVE HARDWARE (Active)" if is_hw else "LIVE HARDWARE",
                type="primary" if is_hw else "secondary",
                use_container_width=True,
                key="hw4_mode_hw",
            ):
                if not is_hw:
                    st.session_state.auto_stream = False
                    st.session_state["_sync_autopoll_widget"] = True
                    st.session_state.auto_detect = True
                    st.session_state.ov_autodetect = True
                    preferred = select_preferred_serial_port(ports)
                    default_p = preferred.device if preferred else ""
                    em.switch_transport(SerialTransport(port=default_p))
                    st.rerun()
        with m_reid:
            if st.button("Identify", help="Send IDENTIFY to ESP32", use_container_width=True, disabled=not (is_hw and connected), key="hw4_id"):
                em.transport.send_command("IDENTIFY", None)
                st.rerun()

        gates = _build_eight_gates(em, ports, is_hw)
        checklist_parts = []
        for gate in gates:
            passed = bool(gate["passed"])
            bg = "rgba(34,197,139,0.20)" if passed else "rgba(71,85,105,0.20)"
            border = "#22C58B" if passed else "#475569"
            icon_color = "#22C58B" if passed else "#64748B"
            name_color = "#F2F6FC" if passed else "#A7B5C8"
            detail_color = "#94A3B8" if passed else "#64748B"
            mark = "&#10004;" if passed else "&bull;"
            checklist_parts.append(
                '<div style="display:flex;align-items:center;gap:10px;padding:6px 2px;'
                'border-bottom:1px dashed rgba(30,54,88,0.45);font-size:0.81rem;">'
                f'<span style="width:18px;height:18px;border-radius:50%;display:inline-flex;'
                f'align-items:center;justify-content:center;flex-shrink:0;font-size:0.70rem;'
                f'background:{bg};border:1px solid {border};color:{icon_color};">{mark}</span>'
                f'<span style="color:{name_color};font-weight:600;">{escape(str(gate["step"]).zfill(2))}. '
                f'{escape(str(gate["name"]))}</span>'
                '<span style="color:#64748B;">&mdash;</span>'
                f'<span style="color:{detail_color};font-family:monospace;font-size:0.76rem;">'
                f'{escape(str(gate["detail"]))}</span></div>'
            )
        checklist_html = "".join(checklist_parts)
        passed_cnt = sum(1 for gate in gates if gate["passed"])

        if is_hw:
            rx_rec = getattr(em.transport, "serial_rx_records", 0)
            p_err = getattr(em.transport, "serial_parse_errors", 0)
            footer_txt = f"Gates Passed: {passed_cnt}/8 | Serial Records: {rx_rec} | Parse Errors: {p_err}"
        else:
            footer_txt = f"Gates Passed: {passed_cnt}/8 (Simulation) | Buffered Frames: {len(em.can_frames)} | Physical Ports: {len(ports)}"

        # Build unindented HTML fragments. Indented HTML inside an interpolated
        # Markdown block can be interpreted as a code block by Streamlit Markdown.
        checklist_card_html = (
            '<div class="ac-card" style="padding:10px 16px;margin-top:6px;">'
            + checklist_html
            + '<div style="margin-top:10px;padding-top:8px;border-top:1px solid #1E3658;'
              'font-family:monospace;font-size:0.73rem;color:#8592A6;">'
            + escape(footer_txt)
            + '</div></div>'
        )
        st.markdown(checklist_card_html, unsafe_allow_html=True)

    with col_right:
        wire_rows_html = "".join(
            f"""
            <tr>
                <td style="padding:6px 8px;font-family:monospace;font-weight:700;color:#31C8D2;border-bottom:1px solid #162844;">{sig}</td>
                <td style="padding:6px 8px;font-family:monospace;color:{'#F4B740' if 'VERIFY' in esp else '#E2E8F0'};border-bottom:1px solid #162844;">{esp}</td>
                <td style="padding:6px 8px;font-family:monospace;color:{'#F4B740' if 'VERIFY' in stm else '#E2E8F0'};border-bottom:1px solid #162844;">{stm}</td>
                <td style="padding:6px 8px;font-family:monospace;color:#CBD5E1;border-bottom:1px solid #162844;">{trp}</td>
                <td style="padding:6px 8px;color:#94A3B8;border-bottom:1px solid #162844;">{fn}</td>
            </tr>
            """
            for sig, esp, stm, trp, fn in WIRING_ROWS
        )

        if is_hw:
            tec = getattr(em.transport, "can_tec", None)
            rec = getattr(em.transport, "can_rec", None)
            bus_st = getattr(em.transport, "can_bus_state", None)
            fovr = getattr(em.transport, "can_fifo_overruns", None)
            tec_v = str(tec) if tec is not None else "N/A"
            rec_v = str(rec) if rec is not None else "N/A"
            bus_v = bus_st if bus_st else "N/A"
            fovr_v = str(fovr) if fovr is not None else "N/A"
            sub_col = "#22C58B" if bus_st == "ERROR_ACTIVE" else "#8592A6"
            tec_sub = "HW Readout" if tec is not None else "Awaiting FW"
            rec_sub = "HW Readout" if rec is not None else "Awaiting FW"
            bus_sub = "Active" if bus_st == "ERROR_ACTIVE" else "Awaiting FW"
            fovr_sub = "HW Readout" if fovr is not None else "Awaiting FW"
            health_note = "Hardware Telemetry — Populated strictly from ESP32/STM32 HEALTH JSON records"
        else:
            tec_v, rec_v, bus_v, fovr_v = "N/A", "N/A", "SIMULATED", "N/A"
            sub_col = "#8592A6"
            tec_sub = rec_sub = fovr_sub = "Simulation Mode"
            bus_sub = "No HW Bus"
            health_note = "Hardware Telemetry — N/A in Simulation Mode (zero fabricated error counters)"

        st.markdown(
            dedent(f"""
            <div class="ac-card" style="padding:14px 16px;">
                <div class="ac-card-title" style="margin-bottom:10px;">
                    <span>Hardware Wiring Reference [VERIFY PINOUTS] &amp; Controller Health</span>
                </div>
                <table style="width:100%;border-collapse:collapse;font-size:0.75rem;margin-bottom:14px;">
                    <thead>
                        <tr style="background:#13243B;color:#CBD5E1;text-align:left;">
                            <th style="padding:6px 8px;border-bottom:1px solid #2A4365;">Signal</th>
                            <th style="padding:6px 8px;border-bottom:1px solid #2A4365;">ESP32 Pin</th>
                            <th style="padding:6px 8px;border-bottom:1px solid #2A4365;">STM32 Pin</th>
                            <th style="padding:6px 8px;border-bottom:1px solid #2A4365;">Transceiver</th>
                            <th style="padding:6px 8px;border-bottom:1px solid #2A4365;">Function / Notes</th>
                        </tr>
                    </thead>
                    <tbody>{wire_rows_html}</tbody>
                </table>

                <div style="font-size:0.84rem;font-weight:700;color:#F2F6FC;margin-bottom:8px;">CAN Controller Health Status</div>
                <div style="display:grid;grid-template-columns:repeat(4, 1fr);gap:8px;">
                    <div style="background:#0B1628;border:1px solid #1E3658;border-radius:7px;padding:9px 10px;">
                        <div style="font-size:0.67rem;color:#8592A6;line-height:1.25;">Transmit Error<br/>Counter (TEC)</div>
                        <div style="font-size:1.10rem;font-weight:700;font-family:monospace;color:#F2F6FC;margin-top:4px;">{tec_v}</div>
                        <div style="font-size:0.66rem;color:{sub_col};margin-top:2px;">{tec_sub}</div>
                    </div>
                    <div style="background:#0B1628;border:1px solid #1E3658;border-radius:7px;padding:9px 10px;">
                        <div style="font-size:0.67rem;color:#8592A6;line-height:1.25;">Receive Error<br/>Counter (REC)</div>
                        <div style="font-size:1.10rem;font-weight:700;font-family:monospace;color:#F2F6FC;margin-top:4px;">{rec_v}</div>
                        <div style="font-size:0.66rem;color:{sub_col};margin-top:2px;">{rec_sub}</div>
                    </div>
                    <div style="background:#0B1628;border:1px solid #1E3658;border-radius:7px;padding:9px 10px;">
                        <div style="font-size:0.67rem;color:#8592A6;line-height:1.25;">Bus State<br/>(Active/Off)</div>
                        <div style="font-size:0.95rem;font-weight:700;font-family:monospace;color:#F2F6FC;margin-top:6px;">{bus_v}</div>
                        <div style="font-size:0.66rem;color:{sub_col};margin-top:2px;">{bus_sub}</div>
                    </div>
                    <div style="background:#0B1628;border:1px solid #1E3658;border-radius:7px;padding:9px 10px;">
                        <div style="font-size:0.67rem;color:#8592A6;line-height:1.25;">RX FIFO<br/>Overruns</div>
                        <div style="font-size:1.10rem;font-weight:700;font-family:monospace;color:#F2F6FC;margin-top:4px;">{fovr_v}</div>
                        <div style="font-size:0.66rem;color:{sub_col};margin-top:2px;">{fovr_sub}</div>
                    </div>
                </div>
                <div style="margin-top:10px;font-family:monospace;font-size:0.70rem;color:#64748B;">
                    {health_note}
                </div>
            </div>
            """).strip(),
            unsafe_allow_html=True,
        )

    e1, e2 = st.columns(2, gap="medium")
    with e1:
        with st.expander(f"Live Verified Telemetry Snapshot ({em.transport.mode})", expanded=False):
            bms = em.latest_bms
            vcu = em.latest_vcu
            last_ts = getattr(em.transport, "last_valid_frame_ts", None) if is_hw else (bms.timestamp if bms else None)
            snap_rows = [
                ("Connection Status", status_label, "#22C58B" if status_label == "HARDWARE VERIFIED" else "#F4B740"),
                ("BMS Voltage / Current (0x180)", f"{bms.voltage_v:.1f} V | {bms.current_a:.1f} A" if bms else "Awaiting 0x180", "#31C8D2" if bms else "#8592A6"),
                ("BMS SOC / Counter (0x180)", f"{bms.soc_pct} % | Cnt {bms.rolling_counter}" if bms else "Awaiting 0x180", "#22C58B" if bms else "#8592A6"),
                ("VCU State (0x181)", vcu.state.name if vcu else "Awaiting 0x181", "#22C58B" if (vcu and vcu.state.name == "NORMAL") else "#8592A6"),
                ("VCU Accepted Voltage (0x181)", f"{vcu.last_accepted_voltage_v:.1f} V" if vcu else "Awaiting 0x181", "#31C8D2" if vcu else "#8592A6"),
                ("VCU Torque / Flags (0x181)", f"{vcu.simulated_torque_pct} % | 0x{vcu.active_fault_flags:02X}" if vcu else "Awaiting 0x181", "#F4B740" if vcu else "#8592A6"),
                ("Last Valid Frame Time", _fmt_ts(last_ts), "#A7B5C8"),
            ]
            render_kv_card("Observed BMS & VCU Values", snap_rows, badge_text=em.transport.mode)

    with e2:
        with st.expander("Connection & Raw Serial Log + Troubleshooting", expanded=False):
            logs = list(getattr(em.transport, "connection_logs", [])) if is_hw else []
            if is_hw and logs:
                st.code("\n".join(logs[-16:]), language="text")
            else:
                st.code(
                    "[INFO] Switch to LIVE HARDWARE and click Connect to view live ESP32 serial output.\n"
                    'Expected JSONL: {"type":"HELLO","fw":"ESP32-BMS-v1","proto":"1.0","can_ok":true}\n'
                    'Expected CAN:   {"type":"CAN","id":"0x180","dir":"TX","data":"8C 0E E2 01 52 00 8E 00"}',
                    language="text",
                )
            st.caption(
                "**Bench Check:** Power off & measure ~60 Ω across `CAN_H`–`CAN_L` (two 120 Ω terminators), "
                "confirm shared `GND`, and verify 3.3 V on both SN65HVD230 transceivers."
            )