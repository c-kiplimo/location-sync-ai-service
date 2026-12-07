"""
Tests for Anomaly Detector Service
"""
from datetime import datetime, timedelta

import pytest

from app.models.schemas import Address, Coordinates, LocationSnapshot
from app.services.anomaly_detector import AnomalyDetector, haversine_km

NAIROBI = Coordinates(latitude=-1.2676, longitude=36.8108)
MOMBASA = Coordinates(latitude=-4.0435, longitude=39.6682)


def snapshot(
    coords=NAIROBI, name="Java House Westlands", phone="+254712345678", minutes_ago=0
):
    return LocationSnapshot(
        locationId=1001,
        name=name,
        coordinates=coords,
        address=Address(street="Woodvale Grove", city="Nairobi", country="Kenya"),
        phone=phone,
        capturedAt=datetime.utcnow() - timedelta(minutes=minutes_ago),
    )


@pytest.fixture
def detector():
    return AnomalyDetector()


def test_haversine_nairobi_to_mombasa():
    assert haversine_km(
        NAIROBI.latitude, NAIROBI.longitude, MOMBASA.latitude, MOMBASA.longitude
    ) == pytest.approx(440, abs=10)


def test_complete_snapshot_without_history_is_not_anomalous(detector):
    result = detector.detect_anomaly(snapshot())
    assert result.isAnomalous is False


def test_large_location_jump_is_anomalous(detector):
    result = detector.detect_anomaly(
        snapshot(coords=MOMBASA), historical=[snapshot(minutes_ago=60)]
    )

    assert result.isAnomalous is True
    assert result.anomalyScore >= 0.9
    assert any(r.startswith("LOCATION_JUMP") for r in result.anomalyReasons)


def test_compares_against_most_recent_snapshot(detector):
    # An old Mombasa snapshot followed by a recent Nairobi one: staying in Nairobi is not a jump
    history = [snapshot(coords=MOMBASA, minutes_ago=600), snapshot(minutes_ago=5)]
    result = detector.detect_anomaly(snapshot(), historical=history)

    assert not any(r.startswith("LOCATION_") for r in result.anomalyReasons)
    assert result.isAnomalous is False


def test_name_change_is_reported(detector):
    result = detector.detect_anomaly(
        snapshot(name="Totally Different Cafe"), historical=[snapshot(minutes_ago=5)]
    )
    assert any(r.startswith("NAME_CHANGED") for r in result.anomalyReasons)


def test_training_does_not_leak_between_requests(detector):
    # A request with enough history to train a model must not change how a later
    # request without history is scored.
    before = detector.detect_anomaly(snapshot()).anomalyScore
    detector.detect_anomaly(
        snapshot(), historical=[snapshot(minutes_ago=i) for i in range(1, 12)]
    )
    after = detector.detect_anomaly(snapshot()).anomalyScore

    assert after == before
