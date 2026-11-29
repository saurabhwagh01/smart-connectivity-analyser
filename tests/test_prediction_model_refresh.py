"""Prediction model refresh when new records arrive (issue #37)."""

import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import backend.main as main  # noqa: E402
import final_predictor as fp  # noqa: E402


COLUMNS = (
    "timestamp, download_mbps, upload_mbps, ping_ms, jitter_ms,"
    " packet_loss, connectivity_score"
)


def make_database(tmp_path):
    path = tmp_path / "history.db"
    connection = sqlite3.connect(path)
    connection.execute(
        """
        CREATE TABLE network_tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            download_mbps REAL,
            upload_mbps REAL,
            ping_ms REAL,
            jitter_ms REAL,
            packet_loss REAL,
            network_type TEXT,
            connectivity_score REAL,
            latitude REAL,
            longitude REAL
        )
        """
    )
    connection.commit()
    connection.close()
    return path


_counter = {"minute": 0}


def add_record(path, score=None, **overrides):
    """Insert one record with a unique, increasing timestamp."""

    _counter["minute"] += 1
    minute = _counter["minute"]
    values = {
        "timestamp": (
            f"2026-11-{1 + minute // 1440:02d}T"
            f"{(minute // 60) % 24:02d}:{minute % 60:02d}:00.000Z"
        ),
        "download_mbps": 40.0 + minute % 7,
        "upload_mbps": 10.0 + minute % 3,
        "ping_ms": 20.0 + minute % 5,
        "jitter_ms": 2.0 + minute % 2,
        "packet_loss": 0.0,
        "connectivity_score": 70.0 + minute % 11 if score is None else score,
    }
    values.update(overrides)
    connection = sqlite3.connect(path)
    connection.execute(
        f"INSERT INTO network_tests ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?)",
        tuple(values[name.strip()] for name in COLUMNS.split(",")),
    )
    connection.commit()
    connection.close()


def add_records(path, count):
    for _ in range(count):
        add_record(path)


def delete_newest(path, count):
    connection = sqlite3.connect(path)
    connection.execute(
        "DELETE FROM network_tests WHERE id IN "
        "(SELECT id FROM network_tests ORDER BY id DESC LIMIT ?)",
        (count,),
    )
    connection.commit()
    connection.close()


class FitCounter:
    """Wrap ``_fit`` to count training runs, optionally slowing them down.

    ``during(call_number)`` runs inside the training call, after training
    has started and before the candidate model is returned. Tests use it
    to change the database deterministically while a model trains.
    """

    def __init__(self, predictor, delay=0.0, error=None, during=None):
        self.calls = 0
        self.delay = delay
        self.error = error
        self.during = during
        self.trained_on = []
        self._original = predictor._fit
        self._lock = threading.Lock()
        predictor._fit = self

    def __call__(self, data):
        with self._lock:
            self.calls += 1
            call_number = self.calls
        self.trained_on.append(fp.training_data_version(data))
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        result = self._original(data)
        if self.during is not None:
            self.during(call_number)
        return result


@pytest.fixture
def db(tmp_path):
    return make_database(tmp_path)


@pytest.fixture
def trained(db):
    add_records(db, 20)
    predictor = fp.FinalConnectivityPredictor(db_path=db)
    assert predictor.train() is True
    return predictor


# ------------------------------------------------------------
# Training-data version and invalidation
# ------------------------------------------------------------

def test_training_records_a_data_version(trained):
    assert trained.ready is True
    assert trained.data_version is not None
    assert trained.record_count == 20
    assert trained.training_samples == 20 - fp.SEQUENCE_LENGTH
    assert trained.stale is False
    assert trained.check_staleness() is False


def test_data_version_is_stable_and_content_based():
    data = [[1, 2, 3, 4, 0, 50]] * 3
    assert fp.training_data_version(data) == fp.training_data_version(data)
    changed = [[1, 2, 3, 4, 0, 50]] * 2 + [[1, 2, 3, 4, 0, 51]]
    assert fp.training_data_version(data) != fp.training_data_version(changed)
    assert fp.training_data_version(data) != fp.training_data_version(data[:2])


def test_new_complete_record_invalidates_model(db, trained):
    old_version = trained.data_version
    add_record(db)

    assert trained.check_staleness() is True
    assert trained.status()["stale"] is True
    assert trained.data_version == old_version


@pytest.mark.parametrize(
    "overrides",
    [
        {"ping_ms": None},
        {"connectivity_score": None},
        {"packet_loss": 150.0},
        {"download_mbps": -1.0},
        {"timestamp": "not-a-timestamp"},
    ],
    ids=["missing-ping", "missing-score", "invalid-loss", "negative", "bad-time"],
)
def test_incomplete_or_invalid_records_do_not_invalidate(db, trained, overrides):
    counter = FitCounter(trained)
    version = trained.data_version
    add_record(db, **overrides)

    assert trained.check_staleness() is False
    assert trained.refresh_if_stale() is False
    assert counter.calls == 0
    assert trained.data_version == version


# ------------------------------------------------------------
# Controlled retraining
# ------------------------------------------------------------

def test_refresh_does_nothing_when_data_unchanged(trained):
    counter = FitCounter(trained)
    model = trained.model

    assert trained.refresh_if_stale() is False
    assert trained.refresh_if_stale() is False
    assert counter.calls == 0
    assert trained.model is model


def test_refresh_retrains_on_new_records(db, trained):
    old_model = trained.model
    old_version = trained.data_version
    add_records(db, 3)

    assert trained.refresh_if_stale() is True
    assert trained.model is not old_model
    assert trained.data_version != old_version
    assert trained.record_count == 23
    assert trained.training_samples == 23 - fp.SEQUENCE_LENGTH
    assert trained.stale is False
    assert trained.last_refresh_error is None

    # A second call with no new data does not retrain again.
    assert trained.refresh_if_stale() is False


def test_refresh_uses_latest_data_for_prediction(db, trained):
    before = trained.predict()
    # A strong, consistent shift in the data the model is trained on.
    for _ in range(30):
        add_record(db, score=5.0)

    assert trained.refresh_if_stale() is True
    after = trained.predict()

    assert after < before
    assert 0.0 <= after <= 100.0


def test_concurrent_refreshes_train_only_once(db, trained):
    add_records(db, 2)
    counter = FitCounter(trained, delay=0.2)
    results = []
    start = threading.Barrier(8)

    def worker():
        start.wait()
        results.append(trained.refresh_if_stale())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert counter.calls == 1
    assert results.count(True) == 1
    assert results.count(False) == 7
    assert trained.stale is False
    assert trained.record_count == 22


def test_prediction_during_refresh_uses_a_complete_model(db, trained):
    add_records(db, 2)
    FitCounter(trained, delay=0.3)
    refresher = threading.Thread(target=trained.refresh_if_stale)
    refresher.start()
    time.sleep(0.05)

    # The previous model keeps serving while the new one trains.
    assert 0.0 <= trained.predict() <= 100.0
    refresher.join(timeout=30)
    assert trained.record_count == 22


# ------------------------------------------------------------
# Data changes while a candidate model is training
# ------------------------------------------------------------

def database_version(predictor):
    return fp.training_data_version(predictor._load_complete_data())


def on_first_call(action):
    def during(call_number):
        if call_number == 1:
            action()
    return during


def test_record_inserted_during_training_is_not_published_as_fresh(
    db, trained
):
    add_record(db)
    counter = FitCounter(
        trained, during=on_first_call(lambda: add_record(db))
    )

    assert trained.refresh_if_stale() is True

    # The first candidate (21 records) was discarded; the published model
    # was trained on the latest data (22 records).
    assert counter.calls == 2
    assert counter.trained_on[0] != counter.trained_on[1]
    assert trained.data_version == counter.trained_on[1]
    assert trained.data_version == database_version(trained)
    assert trained.record_count == 22
    assert trained.training_samples == 22 - fp.SEQUENCE_LENGTH
    assert trained.stale is False
    assert trained.check_staleness() is False
    assert trained.last_refresh_error is None


def test_record_deleted_during_training_is_not_published_as_fresh(
    db, trained
):
    add_record(db)
    counter = FitCounter(
        trained, during=on_first_call(lambda: delete_newest(db, 2))
    )

    assert trained.refresh_if_stale() is True

    assert counter.calls == 2
    assert trained.data_version == counter.trained_on[1]
    assert trained.data_version == database_version(trained)
    assert trained.record_count == 19
    assert trained.stale is False


def test_dataset_deleted_during_training_keeps_previous_model(db, trained):
    old_model = trained.model
    old_version = trained.data_version
    add_record(db)

    def delete_everything():
        delete_newest(db, 1000)

    counter = FitCounter(trained, during=on_first_call(delete_everything))

    assert trained.refresh_if_stale() is False

    # The outdated candidate was discarded, and the now-empty dataset
    # cannot train a replacement.
    assert counter.calls == 1
    assert trained.model is old_model
    assert trained.data_version == old_version
    assert trained.record_count == 20
    assert trained.ready is True
    assert trained.stale is True
    assert trained.latest_data_version == database_version(trained)
    assert "Need at least 9" in trained.last_refresh_error


def test_data_changing_on_every_attempt_discards_candidate(db, trained):
    old_model = trained.model
    old_version = trained.data_version
    add_record(db)
    counter = FitCounter(trained, during=lambda _call: add_record(db))

    assert trained.refresh_if_stale() is False

    assert counter.calls == fp.MAX_REFRESH_ATTEMPTS
    assert trained.model is old_model
    assert trained.data_version == old_version
    assert trained.record_count == 20
    assert trained.ready is True
    assert trained.stale is True
    assert trained.latest_data_version == database_version(trained)
    assert "changed during" in trained.last_refresh_error
    assert trained.status()["stale"] is True

    # This was not a failure of the data itself: once the data is stable,
    # the next request retrains on it.
    counter.during = None
    assert trained.refresh_if_stale() is True
    assert trained.data_version == database_version(trained)
    assert trained.record_count == 20 + 1 + fp.MAX_REFRESH_ATTEMPTS
    assert trained.stale is False
    assert trained.last_refresh_error is None


def test_initial_training_publishes_only_current_data(db):
    add_records(db, 10)
    predictor = fp.FinalConnectivityPredictor(db_path=db)
    counter = FitCounter(
        predictor, during=on_first_call(lambda: add_record(db))
    )

    assert predictor.train() is True
    assert counter.calls == 2
    assert predictor.record_count == 11
    assert predictor.data_version == database_version(predictor)


def test_initial_training_with_data_always_changing_is_not_ready(db):
    add_records(db, 10)
    predictor = fp.FinalConnectivityPredictor(db_path=db)
    FitCounter(predictor, during=lambda _call: add_record(db))

    assert predictor.train() is False
    assert predictor.ready is False
    assert predictor.model is None
    assert "changed during" in predictor.message
    with pytest.raises(RuntimeError):
        predictor.predict()


# ------------------------------------------------------------
# Changes between the final data check and publication
# ------------------------------------------------------------

BLOCKED_WAIT = 0.4  # How long a write must stay blocked to count as blocked.


def start_writer(action, events, predictor):
    """Run ``action`` the way the record endpoints do: under the write lock."""

    committed = threading.Event()

    def run():
        with fp.history_write_lock:
            # What the model looked like at the moment this write committed.
            events.append(predictor.data_version)
            action()
        committed.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, committed


def spy_on_publish_check(predictor, on_check):
    """Call ``on_check`` right after the final pre-publication data check.

    The first ``training_data_version`` call after ``_fit`` returns is the
    check made immediately before the model is published.
    """

    state = {"armed": False}
    original = fp.training_data_version

    def spy(data):
        version = original(data)
        if state["armed"]:
            state["armed"] = False
            on_check()
        return version

    FitCounter(predictor, during=lambda _call: state.update(armed=True))
    return spy


@pytest.mark.parametrize(
    "change", ["insert", "delete"], ids=["record-inserted", "record-deleted"]
)
def test_record_committed_after_final_check_waits_for_publication(
    db, trained, monkeypatch, change
):
    add_record(db)  # Make the model stale so a refresh runs.
    events = []
    writers = []
    action = (lambda: add_record(db)) if change == "insert" else (
        lambda: delete_newest(db, 2)
    )

    def attempt_write_now():
        thread, committed = start_writer(action, events, trained)
        writers.append((thread, committed))
        # The write lock is held by the refresh, so the write cannot commit
        # between the final check and publication.
        assert committed.wait(BLOCKED_WAIT) is False

    monkeypatch.setattr(fp, "training_data_version", spy_on_publish_check(
        trained, attempt_write_now
    ))
    version_checked = fp.training_data_version(trained._load_complete_data())

    assert trained.refresh_if_stale() is True

    # The model was published for exactly the data that was checked...
    assert len(writers) == 1
    assert trained.record_count == 21
    assert trained.data_version == version_checked
    # ...and the write only committed afterwards, once the model was
    # already published (it saw the new data_version, never the old one).
    thread, committed = writers[0]
    thread.join(timeout=30)
    assert committed.is_set()
    assert events == [trained.data_version]

    # The next check sees the change and refreshes on it; the model is
    # never left reported fresh for data that changed.
    assert trained.check_staleness() is True
    assert trained.status()["stale"] is True
    assert trained.refresh_if_stale() is True
    assert trained.data_version == database_version(trained)
    assert trained.stale is False


def test_publication_waits_for_a_write_that_is_committing(db, trained):
    add_record(db)
    committing = threading.Event()
    release = threading.Event()
    finished = []

    def slow_write():
        committing.set()
        assert release.wait(30)
        add_record(db)

    def writer():
        with fp.history_write_lock:
            slow_write()

    writer_thread = threading.Thread(target=writer, daemon=True)
    # The write lock is taken before publication is reached.
    counter = FitCounter(trained)
    writer_thread.start()
    assert committing.wait(30)

    refresher = threading.Thread(
        target=lambda: finished.append(trained.refresh_if_stale()), daemon=True
    )
    refresher.start()
    time.sleep(BLOCKED_WAIT)
    # Training finished, but publication waits for the in-flight write.
    assert counter.calls == 1
    assert finished == []

    release.set()
    writer_thread.join(timeout=30)
    refresher.join(timeout=30)

    # The candidate trained on 21 records is discarded because a record was
    # committed first; the model published is for the data now in the DB.
    assert finished == [True]
    assert counter.calls == 2
    assert trained.data_version == database_version(trained)
    assert trained.record_count == 22
    assert trained.stale is False


def test_record_endpoints_hold_the_write_lock(client):
    def blocked_request(call):
        outcome = {}

        def run():
            outcome["status"] = call().status_code

        thread = threading.Thread(target=run, daemon=True)
        fp.history_write_lock.acquire()
        try:
            thread.start()
            thread.join(BLOCKED_WAIT)
            blocked = thread.is_alive()
        finally:
            fp.history_write_lock.release()
        thread.join(timeout=30)
        return blocked, outcome.get("status")

    record = {
        "download_mbps": 50.0,
        "upload_mbps": 10.0,
        "ping_ms": 20.0,
        "jitter_ms": 2.0,
        "packet_loss": 0.0,
        "connectivity_score": 70.0,
        "network_type": "wifi",
    }

    blocked, status = blocked_request(
        lambda: client.post("/api/network-test", json=record)
    )
    assert blocked is True
    assert status == 200

    blocked, status = blocked_request(
        lambda: client.delete("/api/network-history")
    )
    assert blocked is True
    assert status == 200


def test_lock_is_shared_across_import_styles():
    import importlib

    flat = importlib.import_module("history_lock")
    packaged = importlib.import_module("backend.history_lock")

    assert flat.history_write_lock is packaged.history_write_lock
    assert main.history_write_lock is fp.history_write_lock


# ------------------------------------------------------------
# Failure handling and availability
# ------------------------------------------------------------

def test_failed_refresh_keeps_previous_model(db, trained):
    old_model = trained.model
    old_version = trained.data_version
    old_prediction = trained.predict()
    counter = FitCounter(trained, error=ValueError("boom"))
    add_record(db)

    assert trained.refresh_if_stale() is False
    assert counter.calls == 1
    assert trained.model is old_model
    assert trained.data_version == old_version
    assert trained.ready is True
    assert trained.stale is True
    assert "boom" in trained.last_refresh_error
    assert trained.record_count == 20
    # Still predicts with the last successfully trained model.
    assert isinstance(trained.predict(), float)
    assert old_prediction is not None


def test_failed_refresh_is_not_retried_until_data_changes(db, trained):
    counter = FitCounter(trained, error=ValueError("boom"))
    add_record(db)

    trained.refresh_if_stale()
    trained.refresh_if_stale()
    trained.refresh_if_stale()
    assert counter.calls == 1

    # New data: try again, and recover once training works.
    counter.error = None
    add_record(db)
    assert trained.refresh_if_stale() is True
    assert counter.calls == 2
    assert trained.stale is False
    assert trained.last_refresh_error is None
    assert trained.record_count == 22


def test_insufficient_records_at_start_then_enough(db):
    add_records(db, fp.SEQUENCE_LENGTH)
    predictor = fp.FinalConnectivityPredictor(db_path=db)

    assert predictor.train() is False
    assert predictor.ready is False
    assert "Need at least 9" in predictor.message
    with pytest.raises(RuntimeError):
        predictor.predict()

    add_record(db)
    assert predictor.refresh_if_stale() is True
    assert predictor.ready is True
    assert predictor.record_count == fp.SEQUENCE_LENGTH + 1


def test_insufficient_records_after_training_keeps_previous_model(db, trained):
    old_model = trained.model
    delete_newest(db, 20 - fp.SEQUENCE_LENGTH)

    assert trained.refresh_if_stale() is False
    assert trained.model is old_model
    assert trained.ready is True
    assert trained.stale is True
    assert "Need at least 9" in trained.last_refresh_error


def test_empty_or_missing_table(tmp_path):
    predictor = fp.FinalConnectivityPredictor(db_path=tmp_path / "none.db")
    assert predictor.train() is False
    assert predictor.refresh_if_stale() is False
    assert predictor.ready is False


# ------------------------------------------------------------
# API integration
# ------------------------------------------------------------

def post_record(client, score):
    response = client.post(
        "/api/network-test",
        json={
            "download_mbps": 50.0,
            "upload_mbps": 10.0,
            "ping_ms": 20.0,
            "jitter_ms": 2.0,
            "packet_loss": 0.0,
            "connectivity_score": score,
            "network_type": "wifi",
        },
    )
    assert response.status_code == 200


@pytest.fixture
def api_predictor(client, monkeypatch):
    predictor = fp.FinalConnectivityPredictor(db_path=main.DB_PATH)
    predictor.train()
    monkeypatch.setattr(main, "final_predictor", predictor)
    monkeypatch.setattr(main, "FINAL_PREDICTOR_READY", predictor.ready)
    return predictor


def test_api_becomes_ready_once_enough_records_arrive(client, api_predictor):
    assert client.get("/api/ai/prediction").status_code == 503

    for score in range(60, 60 + fp.SEQUENCE_LENGTH + 1):
        post_record(client, score)

    response = client.get("/api/ai/prediction")
    assert response.status_code == 200
    body = response.json()
    assert body["model_refreshed"] is True
    assert body["training_records"] == fp.SEQUENCE_LENGTH + 1
    assert body["model_status"]["stale"] is False


def test_api_refreshes_only_after_new_eligible_records(client, api_predictor):
    for score in range(60, 75):
        post_record(client, score)

    first = client.get("/api/ai/prediction").json()
    second = client.get("/api/ai/prediction").json()
    assert first["model_refreshed"] is True
    assert second["model_refreshed"] is False
    assert second["training_records"] == 15

    post_record(client, 80)
    status = client.get("/api/ai/status").json()["prediction_model"]
    assert status["loaded"] is True
    assert status["stale"] is True

    third = client.get("/api/ai/prediction").json()
    assert third["model_refreshed"] is True
    assert third["training_records"] == 16
    status = client.get("/api/ai/status").json()["prediction_model"]
    assert status["stale"] is False
    assert status["training_records"] == 16


def test_api_reports_failed_refresh_and_keeps_serving(client, api_predictor):
    for score in range(60, 75):
        post_record(client, score)
    assert client.get("/api/ai/prediction").status_code == 200

    FitCounter(api_predictor, error=ValueError("boom"))
    post_record(client, 90)

    response = client.get("/api/ai/prediction")
    assert response.status_code == 200
    body = response.json()
    assert body["model_refreshed"] is False
    assert body["training_records"] == 15
    assert body["model_status"]["stale"] is True
    assert "boom" in body["model_status"]["last_refresh_error"]


def test_api_status_without_refresh_support(client, monkeypatch):
    class LegacyPredictor:
        record_count = 10
        training_samples = 2

        def predict(self):
            return 75.0

    monkeypatch.setattr(main, "final_predictor", LegacyPredictor())
    monkeypatch.setattr(main, "FINAL_PREDICTOR_READY", True)

    assert client.get("/api/ai/status").json()["prediction_model"] == {
        "name": "HistGradientBoosting",
        "loaded": True,
    }
    body = client.get("/api/ai/prediction").json()
    assert body["predicted_connectivity_score"] == 75.0
    assert body["model_refreshed"] is False
