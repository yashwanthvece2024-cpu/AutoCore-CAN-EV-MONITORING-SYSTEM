"""Unit tests for AutoCore-CAN EV SQLite persistence layer."""

from communication.can_decoder import encode_bms_frame
from config.can_protocol import BMSStatus
from config.settings import MODE_SIMULATION
from core.models import DTCRecord
from database.repositories import AutoCoreRepository


def test_test_run_lifecycle(tmp_path):
    repo = AutoCoreRepository(tmp_path / "test.db")
    run_id = repo.start_test_run(data_source=MODE_SIMULATION, notes="Phase 2 check")
    assert run_id >= 1

    repo.end_test_run(run_id)
    runs = repo.get_test_runs()
    assert len(runs) == 1
    assert runs[0]["data_source"] == MODE_SIMULATION
    assert runs[0]["ended_at"] is not None


def test_log_and_query_can_frames(tmp_path):
    repo = AutoCoreRepository(tmp_path / "test.db")
    run_id = repo.start_test_run()

    f1 = encode_bms_frame(370.0, 50.0, 80, BMSStatus.NORMAL, 1)
    f2 = encode_bms_frame(371.0, 52.0, 80, BMSStatus.NORMAL, 2)
    count = repo.log_can_frames([f1, f2], run_id=run_id)
    assert count == 2

    rows = repo.get_recent_can_events(run_id=run_id)
    assert len(rows) == 2
    assert rows[0]["id_hex"] == "0x180"
    assert rows[0]["data_source"] == MODE_SIMULATION


def test_dtc_upsert_and_resolution(tmp_path):
    repo = AutoCoreRepository(tmp_path / "test.db")
    run_id = repo.start_test_run()

    dtc = DTCRecord(
        code="C00102",
        name="Battery voltage outside configured test range",
        severity="CRITICAL",
        ecu="STM32_VCU",
        active=True,
        occurrence_count=1,
        associated_can_id=0x180,
    )
    repo.upsert_dtc(dtc, run_id=run_id)
    assert len(repo.get_dtcs(run_id=run_id, active_only=True)) == 1

    dtc.active = False
    dtc.occurrence_count = 2
    repo.upsert_dtc(dtc, run_id=run_id)
    assert len(repo.get_dtcs(run_id=run_id, active_only=True)) == 0
    all_dtcs = repo.get_dtcs(run_id=run_id, active_only=False)
    assert len(all_dtcs) == 1
    assert all_dtcs[0]["occurrence_count"] == 2


def test_save_and_query_test_result(tmp_path):
    repo = AutoCoreRepository(tmp_path / "test.db")
    run_id = repo.start_test_run()

    res_id = repo.save_test_result(
        scenario_name="INVALID_VOLTAGE",
        passed=True,
        expected_dtc="C00102",
        observed_dtcs=["C00102"],
        expected_vcu_state="SIMULATED_SAFE_STATE",
        observed_vcu_state="SIMULATED_SAFE_STATE",
        detection_latency_ms=12.4,
        recovery_time_ms=310.0,
        notes="Verified safe state and torque=0%",
        run_id=run_id,
    )
    assert res_id >= 1
    results = repo.get_test_results()
    assert len(results) == 1
    assert results[0]["passed"] == 1
    assert results[0]["expected_dtc"] == "C00102"


def test_save_and_query_ml_prediction(tmp_path):
    repo = AutoCoreRepository(tmp_path / "test.db")
    run_id = repo.start_test_run()

    pred_id = repo.save_ml_prediction(
        predicted_class="Flooding-like",
        confidence=0.94,
        model_status="DEMONSTRATION_SYNTHETIC_MODEL",
        features={"msg_freq_hz": 98.5, "mean_iat_ms": 10.1},
        run_id=run_id,
    )
    assert pred_id >= 1
    preds = repo.get_ml_predictions()
    assert len(preds) == 1
    assert preds[0]["predicted_class"] == "Flooding-like"