# PROJECT CHARTER — AutoCore-CAN EV

**Status:** LOCKED PERMANENT SPECIFICATION  
**Project Name:** AutoCore-CAN EV  
**Project Title:** Low-Cost EV ECU-in-the-Loop Validation, CAN Fault Detection and Diagnostic Response Platform  
**Target Event:** GenHacks  

---

## 1. Locked Problem Statement
Electric vehicles contain multiple Electronic Control Units (ECUs), such as the Battery Management System (BMS) and Vehicle Control Unit (VCU), which exchange critical operating information through CAN communication networks. During ECU development and integration, problems such as missing messages, invalid battery information, communication delays, repeated data, and abnormal CAN traffic can go undetected or become difficult to reproduce and diagnose. The main problem is the lack of an accessible, low-cost, and repeatable platform for testing ECU communication failures, diagnosing faults, and verifying how the receiving controller responds.

## 2. Locked Project Goal
Build an accessible, low-cost automotive ECU validation platform that helps engineers:
1. Reproduce ECU communication failures.
2. Monitor live CAN communication.
3. Detect abnormal CAN messages and communication behaviour.
4. Diagnose communication faults.
5. Verify how the receiving ECU responds.
6. Evaluate programmed simulated safe-state behaviour.
7. Test communication recovery.
8. Generate reliable test evidence.

## 3. Hardware Architecture (Fixed — Do Not Redesign)
* **ESP32 (CP2102 USB-to-UART [VERIFY pinout on assembly]) — Simulated BMS:** Generates synthetic voltage, current, SOC, BMS status, rolling counters; transmits Classical CAN; injects defined faults; receives STM32 VCU frames; bridges frames/events to laptop via USB serial; receives laptop test commands.
* **STM32F103 — Simulated VCU:** Receives CAN from ESP32; validates ID/DLC/voltage/SOC/rolling counters/timing; detects timeouts and abnormal frequency; records project-defined DTCs; enters programmed simulated safe state on critical faults; implements selected UDS subset; transmits VCU status and diagnostic responses.
* **Physical CAN Bus:** Classical CAN 2.0, 500 kbit/s, Standard 11-bit IDs, max 8-byte payload, two SN65HVD230 3.3 V CAN transceivers, proper 120-ohm termination at both bus ends. No Wi-Fi/MQTT/cloud replacement.
* **Laptop Workstation:** Windows 11 local Python/Streamlit engineering workstation.

## 4. CAN Message Specification (Locked)
* **Bus:** Classical CAN 2.0, 500 kbit/s, 11-bit standard IDs, max DLC 8.
* **0x180 — BMS to VCU (100 ms, DLC 8):**
  * Bytes 0–1: Battery Voltage, `uint16` LE, 0.1 V/bit (e.g., 3700 = 370.0 V)
  * Bytes 2–3: Battery Current, `int16` LE, 0.1 A/bit
  * Byte 4: SOC, `uint8`, 0–100%
  * Byte 5: BMS Status, `uint8` (0=Normal, 1=Warning, 2=Critical)
  * Byte 6: Rolling Counter, `uint8` (0–255)
  * Byte 7: Reserved (`0x00`)
* **0x181 — VCU to ESP32 (~100 ms, DLC 8):**
  * Byte 0: VCU State, `uint8` (0=Init, 1=Normal, 2=Warning, 3=Simulated Safe State)
  * Byte 1: Active Fault Flags, `uint8` bitmask
  * Bytes 2–3: Last Accepted Battery Voltage, `uint16` LE, 0.1 V/bit
  * Byte 4: Simulated Torque Request, `uint8`, 0–100%
  * Byte 5: Last Accepted BMS Counter, `uint8`
  * Byte 6: VCU Rolling Counter, `uint8`
  * Byte 7: Reserved (`0x00`)
* **0x182 — VCU Diagnostic Event:** Sent on diagnostic status change (exact byte layout `[VERIFY]` with STM32 firmware).
* **0x700 / 0x708:** Project-defined diagnostic request / response identifiers (not claimed OEM-standard addressing).

## 5. Project-Defined DTCs (Non-OEM)
* `C00101` — BMS communication timeout
* `C00102` — Battery voltage outside configured test range
* `C00103` — Rolling-counter mismatch
* `C00104` — Unknown CAN identifier
* `C00105` — Abnormal message frequency
* `C00106` — Repeated/stale message sequence

## 6. Required 9 Dashboard Pages
1. System Overview (strict separation of BMS generated vs. VCU accepted values)
2. Live CAN Monitor (filterable, pause/resume/clear, non-blocking)
3. BMS & VCU Monitoring (telemetry charts, counters, message age, state transitions)
4. Fault Injection & ECU Validation (8 scenarios; PASS requires observed expected response)
5. Diagnostic Trouble Code Manager (active/historical DTCs, occurrence counts)
6. Diagnostic Console (UDS subset: `0x10`, `0x22`, `0x19`; ISO-TP only where verified)
7. ML-Assisted CAN Anomaly Monitor (Scikit-learn Random Forest on laptop; explainable features; separate from STM32 deterministic logic)
8. Guided Testing (10-step beginner-friendly validation workflow)
9. Test Results & Performance Reports (real metrics, CSV/PDF export, mode-labelled)

## 7. Machine Learning Scope & Honesty Constraints
* Initial candidate: Scikit-learn Random Forest classifier persisted with Joblib.
* Classes: Normal, Flooding-like, Fuzzing-like, Sequence anomaly, Signal anomaly.
* Runs on laptop only; never replaces STM32 deterministic safety/DTC decisions.
* Session-based train/test split; report Precision, Recall, Macro F1, Confusion Matrix, FPR, Inference Latency.
* Synthetic training data must be explicitly labelled synthetic; no claims of real-EV generalization.

## 8. Fixed Engineering Decisions & Exclusions
* **Software-First:** Complete Simulation Mode (`MockTransport`) before Hardware Mode (`SerialTransport`).
* **Labelling:** All simulated outputs must visibly state `SIMULATION MODE — SYNTHETIC DATA`.
* **Stack:** Python 3, Streamlit, Plotly, Pandas, NumPy, PySerial, Scikit-learn, Joblib, SQLite, Pytest.
* **Exclusions:** No paid cloud APIs, no generic IoT/MQTT/Wi-Fi replacement, no claims of full ISO 14229, AUTOSAR, or production automotive qualification.

## 9. GenHacks Submission Requirements
* Verified test suite (`pytest`), working dashboard, live hardware screenshots, honest performance metrics, `README.md`, open-source dependency documentation, GitHub repository, project description, and 3-minute demo video.