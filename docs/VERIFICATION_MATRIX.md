# VERIFICATION MATRIX — AutoCore-CAN EV

Maps every technical claim strictly to verified evidence. Claims remain `NEEDS VERIFICATION` or `NEEDS HARDWARE` until objective test output exists.

| Claim | Required Evidence | Current Status | Evidence / Reference |
| :--- | :--- | :--- | :--- |
| Classical CAN `0x180`/`0x181` binary encode/decode accuracy | Pytest unit test output | **DONE** | `tests/test_protocol.py` (4/4 passed) |
| Offline Simulation Mode (`MockTransport`) reproduces 8 fault modes | Pytest unit test output | **DONE** | `tests/test_mock_transport.py` (9/9 passed) |
| Strict BMS-generated vs. VCU-accepted separation (Simulation) | Pytest asserting invalid voltage/SOC never overwrites VCU accepted values | **DONE** | `test_invalid_voltage_does_not_overwrite_vcu_accepted_value`, `test_invalid_soc_sets_warning_and_preserves_accepted_soc` |
| SQLite local persistence (`test_runs`, `can_events`, `dtc_records`, `test_results`, `ml_predictions`) | Pytest database suite output | **DONE** | `tests/test_database.py` (5/5 passed) |
| Verified ECU communication fault validation & fault-to-response traceability (9 scenarios incl. recovery) | Pytest validation engine output | **NEEDS VERIFICATION** | `tests/test_validation.py` authored this session — pending local `pytest` run |
| Showcase-4 Dashboard Pages 1–2 live rendering | Local Streamlit launch + visual confirmation | **NEEDS VERIFICATION** | Pages 1–2 code provided; pending disk confirmation |
| Dashboard Pages 3–9 operational | Local Streamlit + integration tests | **NOT IMPLEMENTED** | Scheduled next in Phase 2–4 |
| UDS diagnostic subset (`0x10`, `0x22`, `0x19`) & ISO-TP | `tests/test_diagnostics.py` output | **NOT IMPLEMENTED** | Phase 2/3 |
| ML-assisted CAN anomaly analysis (Random Forest vs. rules baseline) | Session-split Precision, Recall, Macro F1, Confusion Matrix, FPR, latency | **NOT IMPLEMENTED** | Phase 4 |
| Physical two-node ESP32–STM32 CAN 500 kbps communication | ESP32 TX + STM32 RX serial/CAN capture log | **NEEDS HARDWARE** | Phase 5 |
| STM32 bxCAN hardware timeout detection & safe-state latency | STM32-local timer capture + `0x181`/`0x182` log | **NEEDS HARDWARE** | Phase 5 |
| Real CAN controller health (`TEC`, `REC`, `BOFF`, `FOVR`) | ESP32 TWAI + STM32 `CAN_ESR`/`CAN_RFxR` hardware readouts | **NEEDS HARDWARE** | Phase 5 |