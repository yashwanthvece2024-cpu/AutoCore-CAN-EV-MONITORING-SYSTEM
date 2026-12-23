"""Session-separated Random Forest training & evaluation pipeline for AutoCore-CAN EV."""

from collections import Counter, defaultdict
from datetime import datetime
import json
import math
from pathlib import Path
import struct
from typing import Dict, List, Tuple
import joblib
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)

import config.settings as app_settings
from communication.mock_transport import MockTransport
from config.can_protocol import CAN_ID_BMS_STATUS, KNOWN_CAN_IDS
from core.event_manager import EventManager

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_ROOT / "ml" / "models"
MODEL_PATH = MODELS_DIR / "rf_can_anomaly.joblib"
METRICS_PATH = MODELS_DIR / "evaluation_metrics.json"

CFG_V_MIN: float = float(getattr(app_settings, "VOLTAGE_MIN_V", 250.0))
CFG_V_MAX: float = float(getattr(app_settings, "VOLTAGE_MAX_V", 420.0))

FEATURE_NAMES: List[str] = [
    "bms_freq_hz",
    "bms_mean_iat_ms",
    "bms_jitter_ms",
    "duplicate_payload_ratio",
    "rolling_counter_anomalies",
    "signal_range_violations",
    "unknown_id_count",
    "can_id_entropy",
]

CLASSES: List[str] = [
    "Normal",
    "Flooding-like",
    "Fuzzing-like",
    "Sequence anomaly",
    "Signal anomaly",
]

# Maps each target class to the simulator fault modes that produce it
CLASS_SCENARIOS: Dict[str, List[str]] = {
    "Normal": ["NORMAL"],
    "Flooding-like": ["FLOOD"],
    "Fuzzing-like": ["UNKNOWN_ID"],
    "Sequence anomaly": ["REPEAT_COUNTER", "STALE_SEQUENCE"],
    "Signal anomaly": ["INVALID_VOLTAGE", "INVALID_SOC"],
}


def extract_window_features(frames: list) -> Dict[str, float]:
    """Extract the exact 8 passive CAN window features used by Page 08."""
    bms_frames = [f for f in frames if f.arbitration_id == CAN_ID_BMS_STATUS]
    bms_ts = np.array([f.timestamp for f in bms_frames], dtype=float)

    if len(bms_ts) >= 2:
        iats = np.diff(bms_ts) * 1000.0
        valid = iats[(iats >= 0.0) & (iats < 5000.0)]
        span_s = float(bms_ts[-1] - bms_ts[0])
        bms_freq_hz = (len(bms_ts) - 1) / span_s if span_s > 1e-6 else 0.0
        bms_mean_iat = float(np.mean(valid)) if len(valid) else 0.0
        bms_jitter = float(np.std(valid)) if len(valid) else 0.0
    else:
        bms_freq_hz = 0.0
        bms_mean_iat = 0.0
        bms_jitter = 0.0

    dup_count = 0
    if len(bms_frames) >= 2:
        for i in range(1, len(bms_frames)):
            if bms_frames[i].data == bms_frames[i - 1].data:
                dup_count += 1
        dup_ratio = dup_count / (len(bms_frames) - 1)
    else:
        dup_ratio = 0.0

    counter_anomalies = 0
    prev_cnt = None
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
    total = max(1, len(frames))
    entropy = -sum((c / total) * math.log2(c / total) for c in id_counts.values())

    return {
        "bms_freq_hz": round(bms_freq_hz, 3),
        "bms_mean_iat_ms": round(bms_mean_iat, 3),
        "bms_jitter_ms": round(bms_jitter, 3),
        "duplicate_payload_ratio": round(dup_ratio, 4),
        "rolling_counter_anomalies": float(counter_anomalies),
        "signal_range_violations": float(sig_violations),
        "unknown_id_count": float(unknown_cnt),
        "can_id_entropy": round(entropy, 4),
    }


def _capture_session_windows(
    target_class: str,
    session_idx: int,
    seed: int,
    ticks_per_session: int = 160,
    window_size: int = 40,
    stride: int = 10,
) -> List[Tuple[List[float], str]]:
    """
    Simulate one completely independent capture session and slice it into
    sliding windows. Varies nominal tick intervals (0.10 s CAN bus rate up to
    0.50 s Streamlit Live Poll rate) so Normal traffic generalizes cleanly.
    """
    rng = np.random.default_rng(seed)
    scenarios = CLASS_SCENARIOS[target_class]
    fault_mode = scenarios[session_idx % len(scenarios)]

    transport = MockTransport(seed=seed)
    transport.connect()
    em = EventManager(transport)

    # Warm up 5 nominal ticks so rolling counters and VCU state initialize cleanly
    sim_t = 10_000.0 + (session_idx * 500.0)
    nominal_dt = float(rng.choice([0.10, 0.25, 0.50]))
    for _ in range(5):
        sim_t += nominal_dt + float(rng.normal(0.0, 0.003))
        em.tick(now=sim_t)

    em.clear_logs()
    em.set_fault_mode(fault_mode)

    for _ in range(ticks_per_session):
        if target_class == "Flooding-like":
            # High-rate burst intervals (8 ms to 22 ms)
            dt = float(rng.uniform(0.008, 0.022))
        else:
            dt = max(0.06, nominal_dt + float(rng.normal(0.0, nominal_dt * 0.06)))
        sim_t += dt
        em.tick(now=sim_t)

    captured = list(em.can_frames)
    samples: List[Tuple[List[float], str]] = []
    for start in range(0, max(0, len(captured) - window_size + 1), stride):
        win = captured[start : start + window_size]
        feats = extract_window_features(win)
        vec = [feats[name] for name in FEATURE_NAMES]
        samples.append((vec, target_class))
    return samples


def train_and_evaluate(
    train_sessions_per_class: int = 7,
    test_sessions_per_class: int = 3,
) -> Dict[str, object]:
    """Build session-separated train/test splits, train RF, and save artifacts."""
    X_train: List[List[float]] = []
    y_train: List[str] = []
    X_test: List[List[float]] = []
    y_test: List[str] = []

    seed_counter = 1000
    for cls_name in CLASSES:
        for s_idx in range(train_sessions_per_class):
            seed_counter += 17
            for vec, lbl in _capture_session_windows(cls_name, s_idx, seed=seed_counter):
                X_train.append(vec)
                y_train.append(lbl)

        for s_idx in range(train_sessions_per_class, train_sessions_per_class + test_sessions_per_class):
            seed_counter += 31
            for vec, lbl in _capture_session_windows(cls_name, s_idx, seed=seed_counter):
                X_test.append(vec)
                y_test.append(lbl)

    X_train_arr = np.array(X_train, dtype=float)
    X_test_arr = np.array(X_test, dtype=float)

    clf = RandomForestClassifier(
        n_estimators=120,
        max_depth=10,
        min_samples_leaf=2,
        random_state=42,
        n_jobs=-1,
    )
    clf.fit(X_train_arr, y_train)
    y_pred = clf.predict(X_test_arr)

    cm = confusion_matrix(y_test, y_pred, labels=CLASSES)
    prec = float(precision_score(y_test, y_pred, average="macro", zero_division=0))
    rec = float(recall_score(y_test, y_pred, average="macro", zero_division=0))
    f1 = float(f1_score(y_test, y_pred, average="macro", zero_division=0))

    # False-positive rate on Normal class (Normal windows misclassified as anomalous)
    normal_idx = CLASSES.index("Normal")
    normal_total = int(np.sum(cm[normal_idx, :]))
    normal_fp = normal_total - int(cm[normal_idx, normal_idx])
    fpr = (normal_fp / normal_total) if normal_total > 0 else 0.0

    feat_imp = {
        name: round(float(imp), 4)
        for name, imp in zip(FEATURE_NAMES, clf.feature_importances_)
    }

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "model": clf,
            "feature_names": FEATURE_NAMES,
            "classes": CLASSES,
            "trained_at": datetime.now().isoformat(),
            "dataset_source": "SIMULATION_CAPTURES (Session-Separated)",
        },
        MODEL_PATH,
    )

    metrics = {
        "model_type": "RandomForestClassifier (n_estimators=120, max_depth=10)",
        "trained_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dataset_source": "SIMULATION_CAPTURES (Not Physical Hardware)",
        "split_strategy": (
            f"Session-Separated ({train_sessions_per_class} train / "
            f"{test_sessions_per_class} unseen test sessions per class)"
        ),
        "train_windows": int(len(X_train)),
        "test_windows": int(len(X_test)),
        "classes": CLASSES,
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "macro_f1": round(f1, 4),
        "false_positive_rate": round(fpr, 4),
        "feature_importance": feat_imp,
        "confusion_matrix": cm.tolist(),
    }
    METRICS_PATH.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return metrics


if __name__ == "__main__":
    result = train_and_evaluate()
    print(f"Saved model:   {MODEL_PATH}")
    print(f"Saved metrics: {METRICS_PATH}")
    print(
        f"Session-Split Test Windows: {result['test_windows']} | "
        f"Precision: {result['precision']} | Recall: {result['recall']} | "
        f"Macro F1: {result['macro_f1']} | Normal FPR: {result['false_positive_rate']}"
    )