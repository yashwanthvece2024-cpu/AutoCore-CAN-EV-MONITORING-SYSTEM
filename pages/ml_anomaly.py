"""PAGE 08 — ML-Assisted CAN Anomaly Analysis (Passive Laptop-Side) for AutoCore-CAN EV."""

from collections import Counter, defaultdict
from datetime import datetime
import json
import math
from pathlib import Path
import struct
import time
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import config.settings as app_settings
from config.can_protocol import CAN_ID_BMS_STATUS, CAN_ID_VCU_STATUS, KNOWN_CAN_IDS, VCUState
from core.event_manager import EventManager
from core.ui_theme import apply_dark_plotly_layout, render_kpi_tile, render_kv_card
from database.repositories import AutoCoreRepository

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_PATH = PROJECT_ROOT / "ml" / "models" / "rf_can_anomaly.joblib"
METRICS_PATH = PROJECT_ROOT / "ml" / "models" / "evaluation_metrics.json"

CFG_V_MIN: float = float(getattr(app_settings, "VOLTAGE_MIN_V", 250.0))
CFG_V_MAX: float = float(getattr(app_settings, "VOLTAGE_MAX_V", 420.0))

ML_TARGET_CLASSES = [
    "Normal",
    "Flooding-like",
    "Fuzzing-like",
    "Sequence anomaly",
    "Signal anomaly",
]


def _compute_per_id_stats(frames: list) -> Dict[int, Dict[str, float]]:
    """
    Compute message frequency (Hz), mean IAT (ms), and jitter (std ms)
    independently per CAN ID so 0x180, 0x181, and diag traffic are never conflated.
    """
    by_id: Dict[int, List[float]] = defaultdict(list)
    for f in frames:
        by_id[f.arbitration_id].append(f.timestamp)

    stats: Dict[int, Dict[str, float]] = {}
    for cid, ts_list in by_id.items():
        if len(ts_list) < 2:
            stats[cid] = {
                "count": float(len(ts_list)),
                "freq_hz": 0.0,
                "mean_iat_ms": 0.0,
                "jitter_ms": 0.0,
            }
            continue
        ts_arr = np.array(ts_list, dtype=float)
        iats = np.diff(ts_arr) * 1000.0
        valid = iats[(iats >= 0.0) & (iats < 5000.0)]
        span_s = float(ts_arr[-1] - ts_arr[0])
        freq_hz = (len(ts_arr) - 1) / span_s if span_s > 1e-6 else 0.0
        stats[cid] = {
            "count": float(len(ts_list)),
            "freq_hz": round(freq_hz, 2),
            "mean_iat_ms": round(float(np.mean(valid)), 2) if len(valid) else 0.0,
            "jitter_ms": round(float(np.std(valid)), 2) if len(valid) else 0.0,
        }
    return stats


def extract_live_window_features(frames: list) -> Tuple[Dict[str, float], Dict[int, Dict[str, float]]]:
    """
    Extract real passive CAN window features (per-ID timing, rolling-counter anomalies,
    signal-range violations, duplicate payload ratio, and CAN ID Shannon entropy).
    """
    per_id = _compute_per_id_stats(frames)

    if not frames:
        return (
            {
                "window_frames": 0.0,
                "bms_freq_hz": 0.0,
                "bms_mean_iat_ms": 0.0,
                "bms_jitter_ms": 0.0,
                "duplicate_payload_ratio": 0.0,
                "rolling_counter_anomalies": 0.0,
                "signal_range_violations": 0.0,
                "unknown_id_count": 0.0,
                "can_id_entropy": 0.0,
            },
            per_id,
        )

    bms_frames = [f for f in frames if f.arbitration_id == CAN_ID_BMS_STATUS]
    bms_stat = per_id.get(CAN_ID_BMS_STATUS, {"freq_hz": 0.0, "mean_iat_ms": 0.0, "jitter_ms": 0.0})

    dup_count = 0
    if len(bms_frames) >= 2:
        for i in range(1, len(bms_frames)):
            if bms_frames[i].data == bms_frames[i - 1].data:
                dup_count += 1
        dup_ratio = dup_count / (len(bms_frames) - 1)
    else:
        dup_ratio = 0.0

    counter_anomalies = 0
    prev_cnt: Optional[int] = None
    for f in bms_frames:
        if len(f.data) >= 7:
            cnt = f.data[6]
            if prev_cnt is not None and cnt != ((prev_cnt + 1) % 256):
                counter_anomalies += 1
            prev_cnt = cnt

    sig_violations = 0
    for f in bms_frames:
        if len(f.data) >= 5:
            raw_v = struct.unpack("<H", f.data[0:2])[0]
            volt_v = raw_v * 0.1
            soc = f.data[4]
            if volt_v < CFG_V_MIN or volt_v > CFG_V_MAX or soc > 100:
                sig_violations += 1

    unknown_cnt = sum(1 for f in frames if f.arbitration_id not in KNOWN_CAN_IDS)

    id_counts = Counter(f.arbitration_id for f in frames)
    total = len(frames)
    entropy = -sum((c / total) * math.log2(c / total) for c in id_counts.values())

    features = {
        "window_frames": float(total),
        "bms_freq_hz": float(bms_stat["freq_hz"]),
        "bms_mean_iat_ms": float(bms_stat["mean_iat_ms"]),
        "bms_jitter_ms": float(bms_stat["jitter_ms"]),
        "duplicate_payload_ratio": round(dup_ratio, 3),
        "rolling_counter_anomalies": float(counter_anomalies),
        "signal_range_violations": float(sig_violations),
        "unknown_id_count": float(unknown_cnt),
        "can_id_entropy": round(entropy, 3),
    }
    return features, per_id


@st.cache_data(ttl=30, show_spinner=False)
def _load_evaluation_metrics() -> Optional[Dict[str, Any]]:
    if not METRICS_PATH.exists():
        return None
    try:
        return json.loads(METRICS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


@st.cache_resource(show_spinner=False)
def _load_trained_model_cached(model_path: str, modified_ns: int, file_size: int):
    """Load the model once per artifact version instead of unpickling on each rerun."""
    import joblib

    bundle = joblib.load(model_path)
    model = bundle["model"] if isinstance(bundle, dict) and "model" in bundle else bundle
    feature_order = (
        bundle.get("feature_names")
        if isinstance(bundle, dict)
        else [
            "bms_freq_hz",
            "bms_mean_iat_ms",
            "bms_jitter_ms",
            "duplicate_payload_ratio",
            "rolling_counter_anomalies",
            "signal_range_violations",
            "unknown_id_count",
            "can_id_entropy",
        ]
    )
    if not feature_order:
        feature_order = [
            "bms_freq_hz",
            "bms_mean_iat_ms",
            "bms_jitter_ms",
            "duplicate_payload_ratio",
            "rolling_counter_anomalies",
            "signal_range_violations",
            "unknown_id_count",
            "can_id_entropy",
        ]
    return model, tuple(feature_order)


def _run_trained_inference(features: Dict[str, float]) -> Tuple[Optional[str], Optional[float], Optional[float], Optional[str]]:
    """Run cached trained-model inference; return prediction, confidence, latency, error."""
    if not MODEL_PATH.exists():
        return None, None, None, None
    try:
        stat = MODEL_PATH.stat()
        model, feature_order = _load_trained_model_cached(
            str(MODEL_PATH), stat.st_mtime_ns, stat.st_size
        )
        vec = np.array([[float(features.get(k, 0.0)) for k in feature_order]], dtype=float)
        t0 = time.perf_counter()
        pred = str(model.predict(vec)[0])
        conf = float(np.max(model.predict_proba(vec)[0])) if hasattr(model, "predict_proba") else None
        lat_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return pred, conf, lat_ms, None
    except Exception as exc:
        return None, None, None, str(exc)


def _build_id_distribution_chart(per_id: Dict[int, Dict[str, float]]) -> go.Figure:
    labels = [f"0x{cid:03X}" for cid in sorted(per_id.keys())]
    counts = [int(per_id[cid]["count"]) for cid in sorted(per_id.keys())]
    colors = [
        "#31C8D2"
        if cid == CAN_ID_BMS_STATUS
        else ("#2563EB" if cid == CAN_ID_VCU_STATUS else ("#F4B740" if cid in KNOWN_CAN_IDS else "#EF5350"))
        for cid in sorted(per_id.keys())
    ]
    fig = go.Figure(
        go.Bar(
            x=labels,
            y=counts,
            marker_color=colors,
            text=counts,
            textposition="auto",
        )
    )
    apply_dark_plotly_layout(fig, height=205, y_title="Frames")
    fig.update_xaxes(type="category")  # Keep hex IDs as labels (0x180, 0x181), not 384/385
    fig.update_layout(showlegend=False)
    return fig


def _build_feature_importance_chart(importances: Dict[str, float]) -> go.Figure:
    items = sorted(importances.items(), key=lambda kv: kv[1])
    fig = go.Figure(
        go.Bar(
            x=[v for _, v in items],
            y=[k for k, _ in items],
            orientation="h",
            marker_color="#31C8D2",
        )
    )
    apply_dark_plotly_layout(fig, height=240, y_title="")
    fig.update_layout(xaxis_title="Importance", showlegend=False)
    return fig


def _build_confusion_matrix_chart(matrix: List[List[int]], classes: List[str]) -> go.Figure:
    fig = go.Figure(
        go.Heatmap(
            z=matrix,
            x=classes,
            y=classes,
            colorscale=[[0.0, "#0B1628"], [0.5, "#1E3A63"], [1.0, "#31C8D2"]],
            text=matrix,
            texttemplate="%{text}",
            showscale=False,
        )
    )
    apply_dark_plotly_layout(fig, height=270, y_title="True Class")
    fig.update_layout(xaxis_title="Predicted Class")
    return fig


def render(em: EventManager, repo: AutoCoreRepository) -> None:
    """Render PAGE 08 — ML-Assisted CAN Anomaly Analysis."""
    st.markdown(
        '<div style="font-size:0.74rem;color:#8592A6;margin-bottom:2px;">'
        'ECU-in-the-Loop Validation Workstation / <span style="color:#A7B5C8;">ML Anomaly Analysis</span></div>'
        '<div style="font-size:1.35rem;font-weight:700;color:#F2F6FC;margin-bottom:8px;">08. ML-Assisted CAN Anomaly Analysis</div>',
        unsafe_allow_html=True,
    )

    with st.expander("ℹ What is ML-Assisted CAN Anomaly Analysis & why is it important?", expanded=False):
        st.markdown(
            "- **Purpose:** Computes real statistical, per-ID timing, sequence, and signal-range features on the laptop to classify passive CAN traffic (`Normal`, `Flooding-like`, `Fuzzing-like`, `Sequence anomaly`, `Signal anomaly`).\n"
            "- **Safety Boundary:** Laptop ML is **strictly advisory**. Deterministic embedded rules on the **STM32F103 VCU** remain solely responsible for fault detection, DTC latching, and safe-state torque cutoff.\n"
            "- **Training:** Run `python -m ml.train_model` in PowerShell to train and evaluate the session-separated Random Forest model (`ml/models/rf_can_anomaly.joblib`)."
        )

    st.markdown(
        """
        <div style="background:rgba(49,200,210,0.09);border:1px solid #31C8D2;border-left:4px solid #31C8D2;
                    border-radius:7px;padding:8px 14px;margin-bottom:12px;font-size:0.79rem;color:#CBD5E1;">
            <b>ARCHITECTURAL BOUNDARY:</b> Passive laptop-side analysis only.
            <b>STM32 deterministic rules</b> remain solely responsible for ECU fault detection and safe-state decisions.
            Evaluation uses strict <b>session-separated</b> train/test splits (never random frame shuffling within one capture).
        </div>
        """,
        unsafe_allow_html=True,
    )

    mode = em.transport.mode
    window = list(em.can_frames)[-100:]
    feats, per_id = extract_live_window_features(window)

    model_exists = MODEL_PATH.exists()
    eval_metrics = _load_evaluation_metrics()
    pred_class, pred_conf, inf_ms, inf_err = (
        _run_trained_inference(feats) if (model_exists and len(window) >= 4) else (None, None, None, None)
    )

    # =========================================================================
    # TOP 4 KPI STATUS TILES
    # =========================================================================
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        ds_sub = str(eval_metrics.get("dataset_source", "Random Forest")) if isinstance(eval_metrics, dict) else "NOT AVAILABLE"
        render_kpi_tile(
            "Model Status",
            "TRAINED" if model_exists else "MODEL NOT TRAINED",
            ds_sub if model_exists else "Run: python -m ml.train_model",
            tone="green" if model_exists else "amber",
        )
    with k2:
        conf_sub = f"Confidence: {pred_conf * 100:.1f}% | {mode}" if pred_conf is not None else f"Data Source: {mode}"
        pred_tone = (
            "green"
            if pred_class == "Normal"
            else ("red" if pred_class else "grey")
        )
        render_kpi_tile(
            "ML Prediction",
            pred_class if pred_class else ("AWAITING FRAMES" if model_exists else "NOT AVAILABLE"),
            conf_sub,
            tone=pred_tone,
        )
    with k3:
        macro_f1 = eval_metrics.get("macro_f1") if isinstance(eval_metrics, dict) else None
        render_kpi_tile(
            "Macro F1 (Session Split)",
            f"{float(macro_f1):.3f}" if macro_f1 is not None else "N/A",
            f"Unseen test windows: {eval_metrics.get('test_windows', '—')}" if isinstance(eval_metrics, dict) else "Model not evaluated",
            tone="indigo" if macro_f1 is not None else "grey",
        )
    with k4:
        render_kpi_tile(
            "Inference Latency",
            f"{inf_ms:.3f} ms" if inf_ms is not None else "N/A",
            "Host monotonic clock",
            tone="blue" if inf_ms is not None else "grey",
        )

    if inf_err:
        st.error(f"Model inference error: `{inf_err}`")

    # =========================================================================
    # SEPARATION PANEL: STM32 DETERMINISTIC DECISION vs LAPTOP ML ADVISORY
    # =========================================================================
    vcu = em.latest_vcu
    active_dtcs = em.dtc_manager.get_active_dtcs()
    s1, s2 = st.columns(2, gap="medium")
    with s1:
        vcu_st_name = vcu.state.name if vcu else "NOT RESPONDING"
        vcu_col = (
            "#22C58B"
            if (vcu and vcu.state == VCUState.NORMAL)
            else ("#F4B740" if (vcu and vcu.state == VCUState.WARNING) else ("#EF5350" if vcu else "#8592A6"))
        )
        det_rows = [
            ("Authority Level", "PRIMARY SAFETY CONTROLLER (STM32)", "#31C8D2"),
            ("VCU Operating State (0x181)", vcu_st_name, vcu_col),
            ("Active Fault Flags (Byte 1)", f"0x{vcu.active_fault_flags:02X}" if vcu else "—", "#EF5350" if (vcu and vcu.active_fault_flags) else "#22C58B"),
            ("Active DTCs", ", ".join(d.code for d in active_dtcs) if active_dtcs else "None", "#FCA5A5" if active_dtcs else "#22C58B"),
        ]
        render_kv_card("STM32 Deterministic Fault Decision", det_rows, badge_text="AUTHORITATIVE", badge_color="#22C58B")

    with s2:
        ml_col = "#22C58B" if pred_class == "Normal" else ("#EF5350" if pred_class else "#8592A6")
        ml_rows = [
            ("Authority Level", "PASSIVE ADVISORY ONLY (LAPTOP)", "#F4B740"),
            ("Predicted Anomaly Class", pred_class if pred_class else ("Awaiting >= 4 frames" if model_exists else "MODEL NOT TRAINED / NOT AVAILABLE"), ml_col),
            ("Model Confidence", f"{pred_conf * 100:.1f} %" if pred_conf is not None else "N/A", "#F2F6FC" if pred_conf is not None else "#8592A6"),
            ("Live Input Source", f"{mode} (Window: {int(feats['window_frames'])} frames)", "#A7B5C8"),
        ]
        render_kv_card("Laptop ML Anomaly Advisory", ml_rows, badge_text="SUPPORTING ONLY", badge_color="#F4B740")

    # =========================================================================
    # MIDDLE SPLIT: REAL-TIME FEATURE EXTRACTOR + PER-ID TIMING & ID DISTRIBUTION
    # =========================================================================
    col_feat, col_dist = st.columns([1.05, 1.0], gap="medium")

    with col_feat:
        st.markdown("#### Live CAN Window Feature Vector (Last 100 Frames)")
        feat_rows = [
            ("Frames Analyzed in Window", str(int(feats["window_frames"])), "#31C8D2"),
            ("0x180 BMS Message Frequency", f"{feats['bms_freq_hz']:.2f} Hz (Per-ID)", "#31C8D2"),
            ("0x180 Mean Inter-Arrival Time", f"{feats['bms_mean_iat_ms']:.2f} ms (Per-ID)", "#F2F6FC"),
            ("0x180 Timing Jitter (IAT Std Dev)", f"{feats['bms_jitter_ms']:.2f} ms", "#F4B740"),
            (
                "0x180 Duplicate Payload Ratio",
                f"{feats['duplicate_payload_ratio']:.3f}",
                "#EF5350" if feats["duplicate_payload_ratio"] > 0.3 else "#22C58B",
            ),
            (
                "0x180 Rolling-Counter Anomalies",
                str(int(feats["rolling_counter_anomalies"])),
                "#EF5350" if feats["rolling_counter_anomalies"] > 0 else "#22C58B",
            ),
            (
                "0x180 Signal-Range Violations",
                str(int(feats["signal_range_violations"])),
                "#EF5350" if feats["signal_range_violations"] > 0 else "#22C58B",
            ),
            (
                "Unknown CAN IDs in Window",
                str(int(feats["unknown_id_count"])),
                "#EF5350" if feats["unknown_id_count"] > 0 else "#22C58B",
            ),
            ("CAN ID Shannon Entropy", f"{feats['can_id_entropy']:.3f} bits", "#CBD5E1"),
        ]
        render_kv_card(
            title="Live Feature Extractor Output",
            rows=feat_rows,
            badge_text=f"{mode} | PER-ID TIMING",
            badge_color="#31C8D2",
        )

    with col_dist:
        st.markdown("#### Per-ID Timing Breakdown & CAN ID Distribution")
        if per_id:
            st.plotly_chart(_build_id_distribution_chart(per_id), use_container_width=True, key="ml_id_dist_chart")
            id_df = pd.DataFrame(
                [
                    {
                        "CAN ID": f"0x{cid:03X}",
                        "Role": (
                            "BMS Telemetry"
                            if cid == CAN_ID_BMS_STATUS
                            else ("VCU Status" if cid == CAN_ID_VCU_STATUS else ("Diagnostic" if cid in KNOWN_CAN_IDS else "Unknown / Injected"))
                        ),
                        "Frames": int(st_d["count"]),
                        "Freq (Hz)": st_d["freq_hz"],
                        "Mean IAT (ms)": st_d["mean_iat_ms"],
                        "Jitter (ms)": st_d["jitter_ms"],
                    }
                    for cid, st_d in sorted(per_id.items())
                ]
            )
            st.dataframe(id_df, use_container_width=True, hide_index=True, height=150)
        else:
            st.info("Start Simulation (Sidebar) or connect Hardware (**Page 04**) to extract live per-ID CAN features.")

    # =========================================================================
    # MODEL EVALUATION, FEATURE IMPORTANCE & CONFUSION MATRIX
    # =========================================================================
    st.markdown("#### Model Evaluation, Feature Importance & Confusion Matrix")
    if not model_exists or eval_metrics is None:
        st.markdown(
            f"""
            <div class="ac-card" style="border-left:4px solid #F4B740;">
                <div class="ac-card-title">
                    <span>MODEL NOT TRAINED / NOT AVAILABLE</span>
                    <span style="font-size:0.70rem;font-family:monospace;padding:2px 8px;border-radius:4px;
                                 border:1px solid #F4B740;color:#F4B740;">ZERO FABRICATED METRICS</span>
                </div>
                <div style="font-size:0.82rem;color:#CBD5E1;line-height:1.55;">
                    No trained artifact was found at <code>ml/models/rf_can_anomaly.joblib</code> or
                    <code>ml/models/evaluation_metrics.json</code>.<br/>
                    Run <code>python -m ml.train_model</code> in your project terminal to train the session-separated
                    Random Forest model on synthetic AutoCore-CAN EV sessions.<br/>
                    <span style="color:#8592A6;">
                    Target classes: {", ".join(ML_TARGET_CLASSES)}
                    </span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        ev_c1, ev_c2 = st.columns([1.0, 1.0], gap="medium")
        with ev_c1:
            eval_rows = [
                ("Dataset Source", str(eval_metrics.get("dataset_source", "SIMULATION_CAPTURES")), "#F4B740"),
                ("Split Strategy", str(eval_metrics.get("split_strategy", "Session-Separated")), "#31C8D2"),
                ("Train / Test Windows", f"{eval_metrics.get('train_windows', '—')} / {eval_metrics.get('test_windows', '—')}", "#F2F6FC"),
                ("Precision (Macro)", f"{float(eval_metrics.get('precision', 0.0)):.4f}", "#22C58B"),
                ("Recall (Macro)", f"{float(eval_metrics.get('recall', 0.0)):.4f}", "#22C58B"),
                ("Macro F1 Score", f"{float(eval_metrics.get('macro_f1', 0.0)):.4f}", "#31C8D2"),
                ("Normal False-Positive Rate", f"{float(eval_metrics.get('false_positive_rate', 0.0)):.4f}", "#F4B740"),
                ("Trained At", str(eval_metrics.get("trained_at", "—")), "#A7B5C8"),
            ]
            render_kv_card("Session-Split Evaluation Metrics", eval_rows, badge_text="VERIFIED EVAL", badge_color="#22C58B")
            if isinstance(eval_metrics.get("feature_importance"), dict):
                st.plotly_chart(
                    _build_feature_importance_chart(eval_metrics["feature_importance"]),
                    use_container_width=True,
                    key="ml_feat_imp_chart",
                )
        with ev_c2:
            cm = eval_metrics.get("confusion_matrix")
            classes = eval_metrics.get("classes", ML_TARGET_CLASSES)
            if isinstance(cm, list) and cm:
                st.markdown("**Confusion Matrix (Unseen Holdout Sessions)**")
                st.plotly_chart(_build_confusion_matrix_chart(cm, classes), use_container_width=True, key="ml_cm_chart")
            else:
                st.caption("Confusion matrix not present in evaluation_metrics.json.")

    # =========================================================================
    # SAVED PREDICTION HISTORY (SQLite)
    # =========================================================================
    st.markdown("#### Saved Prediction History (SQLite)")
    preds = repo.get_ml_predictions(limit=50)
    if preds:
        pred_df = pd.DataFrame(preds)
        st.dataframe(pred_df, use_container_width=True, hide_index=True, height=200)
        st.download_button(
            "⬇ Export Prediction History (CSV)",
            data=pred_df.to_csv(index=False).encode("utf-8"),
            file_name=f"autocore_ml_predictions_{datetime.now().strftime('%H%M%S')}.csv",
            mime="text/csv",
            key="ml_exp_csv",
        )
    else:
        st.caption("No ML predictions saved in SQLite yet.")