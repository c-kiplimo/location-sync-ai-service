"""
Anomaly Detection Service

Uses Isolation Forest to detect suspicious location data patterns
"""
import math
import numpy as np
from typing import List, Optional, Tuple
from sklearn.ensemble import IsolationForest
from app.models.schemas import LocationSnapshot, AnomalyDetectionResponse


class AnomalyDetector:
    """Detects anomalies in location snapshots using Isolation Forest"""

    MIN_TRAINING_SNAPSHOTS = 10
    MAJOR_MOVE_KM = 50.0
    MINOR_MOVE_KM = 1.0

    def __init__(self, contamination: float = 0.1):
        """
        Initialize anomaly detector

        Args:
            contamination: Expected proportion of outliers (default 10%)
        """
        self.contamination = contamination

    def detect_anomaly(
        self,
        snapshot: LocationSnapshot,
        historical: Optional[List[LocationSnapshot]] = None,
    ) -> AnomalyDetectionResponse:
        """
        Detect if a snapshot is anomalous

        Args:
            snapshot: Current snapshot to check
            historical: Historical snapshots for training (optional)

        Returns:
            Anomaly detection result
        """
        # Extract features from snapshot
        features = self._extract_features(snapshot)

        # With enough history, score against a model trained for this request only. Training the
        # shared instance would leak one location's model into every later request.
        if historical and len(historical) >= self.MIN_TRAINING_SNAPSHOTS:
            model = self._train_on_historical(historical)
            anomaly_score = self._calculate_anomaly_score(model, features)
        else:
            anomaly_score, _ = self._rule_based_detection(snapshot)

        # Compare against the most recent historical snapshot, whatever the history size
        history_score, history_reasons = self._compare_with_history(
            snapshot, historical
        )
        anomaly_score = max(anomaly_score, history_score)
        is_anomalous = anomaly_score > 0.5

        # Identify reasons for anomaly
        reasons = (
            self._identify_anomaly_reasons(snapshot, anomaly_score) + history_reasons
        )

        # Calculate confidence
        confidence = min(abs(anomaly_score - 0.5) * 2, 1.0)

        return AnomalyDetectionResponse(
            anomalyScore=anomaly_score,
            isAnomalous=is_anomalous,
            anomalyReasons=reasons,
            confidence=confidence,
        )

    def _extract_features(self, snapshot: LocationSnapshot) -> np.ndarray:
        """Extract numerical features from snapshot"""
        features = []

        # Coordinate features
        if snapshot.coordinates:
            features.extend(
                [
                    snapshot.coordinates.latitude,
                    snapshot.coordinates.longitude,
                    abs(snapshot.coordinates.latitude),  # Distance from equator
                    abs(snapshot.coordinates.longitude),  # Distance from prime meridian
                ]
            )
        else:
            features.extend([0, 0, 0, 0])

        # Completeness features
        features.append(1 if snapshot.name else 0)
        features.append(1 if snapshot.address else 0)
        features.append(1 if snapshot.phone else 0)
        features.append(1 if snapshot.openingHours else 0)
        features.append(len(snapshot.categories) if snapshot.categories else 0)
        features.append(1 if snapshot.website else 0)
        features.append(len(snapshot.description) if snapshot.description else 0)

        # Address completeness
        if snapshot.address:
            features.append(1 if snapshot.address.street else 0)
            features.append(1 if snapshot.address.city else 0)
            features.append(1 if snapshot.address.country else 0)
        else:
            features.extend([0, 0, 0])

        return np.array(features).reshape(1, -1)

    def _train_on_historical(
        self, historical: List[LocationSnapshot]
    ) -> IsolationForest:
        """Train a fresh Isolation Forest on this request's historical snapshots"""
        X = np.array([self._extract_features(h).flatten() for h in historical])
        model = IsolationForest(
            contamination=self.contamination, random_state=42, n_estimators=100
        )
        model.fit(X)
        return model

    def _calculate_anomaly_score(
        self, model: IsolationForest, features: np.ndarray
    ) -> float:
        """Calculate anomaly score using a trained model"""
        # score_samples returns roughly -0.5 (outlier) .. 0.5 (inlier); map to 0-1, higher = more anomalous
        score = model.score_samples(features)[0]
        normalized_score = 1 - ((score + 0.5) / 1.0)
        return max(0, min(1, normalized_score))

    def _compare_with_history(
        self, snapshot: LocationSnapshot, historical: Optional[List[LocationSnapshot]]
    ) -> Tuple[float, List[str]]:
        """
        Compare the snapshot with the most recent historical snapshot.

        Returns:
            (anomaly_score, reasons); (0.0, []) when there is nothing to compare
        """
        if not historical:
            return 0.0, []

        previous = max(historical, key=lambda h: h.capturedAt)
        indicators: List[float] = []
        reasons: List[str] = []

        if snapshot.coordinates and previous.coordinates:
            moved_km = haversine_km(
                previous.coordinates.latitude,
                previous.coordinates.longitude,
                snapshot.coordinates.latitude,
                snapshot.coordinates.longitude,
            )
            if moved_km > self.MAJOR_MOVE_KM:
                indicators.append(0.9)
                reasons.append(
                    f"LOCATION_JUMP: Moved {moved_km:.0f} km since last snapshot"
                )
            elif moved_km > self.MINOR_MOVE_KM:
                indicators.append(0.6)
                reasons.append(
                    f"LOCATION_SHIFT: Moved {moved_km:.1f} km since last snapshot"
                )

        if (
            snapshot.name
            and previous.name
            and snapshot.name.strip().lower() != previous.name.strip().lower()
        ):
            indicators.append(0.5)
            reasons.append(f"NAME_CHANGED: '{previous.name}' -> '{snapshot.name}'")

        if snapshot.phone and previous.phone and snapshot.phone != previous.phone:
            indicators.append(0.4)
            reasons.append("PHONE_CHANGED: Phone number differs from last snapshot")

        return (max(indicators) if indicators else 0.0), reasons

    def _rule_based_detection(self, snapshot: LocationSnapshot) -> tuple[float, bool]:
        """
        Rule-based anomaly detection when no historical data available

        Returns:
            (anomaly_score, is_anomalous)
        """
        anomaly_indicators = []

        # Check for null island
        if snapshot.coordinates:
            if (
                snapshot.coordinates.latitude == 0
                and snapshot.coordinates.longitude == 0
            ):
                anomaly_indicators.append(0.9)

        # Check for extreme coordinates
        if snapshot.coordinates:
            if abs(snapshot.coordinates.latitude) > 85:
                anomaly_indicators.append(0.7)

        # Check for missing critical fields
        missing_critical = 0
        if not snapshot.name:
            missing_critical += 1
        if not snapshot.coordinates:
            missing_critical += 1
        if not snapshot.address:
            missing_critical += 1

        if missing_critical >= 2:
            anomaly_indicators.append(0.8)
        elif missing_critical == 1:
            anomaly_indicators.append(0.4)

        # Check for suspicious patterns
        if snapshot.phone and len(snapshot.phone) < 8:
            anomaly_indicators.append(0.3)

        if snapshot.name and len(snapshot.name) < 2:
            anomaly_indicators.append(0.5)

        # Calculate overall score
        if anomaly_indicators:
            anomaly_score = max(anomaly_indicators)
        else:
            anomaly_score = 0.1  # Low baseline

        is_anomalous = anomaly_score > 0.5

        return anomaly_score, is_anomalous

    def _identify_anomaly_reasons(
        self, snapshot: LocationSnapshot, anomaly_score: float
    ) -> List[str]:
        """Identify specific reasons for anomaly"""
        reasons: List[str] = []

        if anomaly_score < 0.3:
            return reasons

        # Check specific anomaly patterns
        if snapshot.coordinates:
            if (
                snapshot.coordinates.latitude == 0
                and snapshot.coordinates.longitude == 0
            ):
                reasons.append("SUSPICIOUS_NULL_ISLAND: Coordinates are (0,0)")

            if abs(snapshot.coordinates.latitude) > 85:
                reasons.append("EXTREME_COORDINATES: Location near poles")

        # Missing critical data
        missing_fields = []
        if not snapshot.name:
            missing_fields.append("name")
        if not snapshot.coordinates:
            missing_fields.append("coordinates")
        if not snapshot.address:
            missing_fields.append("address")

        if len(missing_fields) >= 2:
            reasons.append(f"MISSING_CRITICAL_FIELDS: {', '.join(missing_fields)}")

        # Data quality issues
        if snapshot.phone and len(snapshot.phone) < 8:
            reasons.append("SUSPICIOUS_PHONE: Phone number too short")

        if snapshot.name and len(snapshot.name) < 2:
            reasons.append("SUSPICIOUS_NAME: Name too short")

        # Completeness score
        completeness = self._calculate_completeness(snapshot)
        if completeness < 0.4:
            reasons.append(f"LOW_COMPLETENESS: Only {completeness*100:.0f}% complete")

        return reasons

    def _calculate_completeness(self, snapshot: LocationSnapshot) -> float:
        """Calculate data completeness ratio"""
        total_fields = 10
        filled_fields = 0

        if snapshot.name:
            filled_fields += 1
        if snapshot.coordinates:
            filled_fields += 1
        if snapshot.address:
            filled_fields += 1
        if snapshot.phone:
            filled_fields += 1
        if snapshot.openingHours:
            filled_fields += 1
        if snapshot.categories:
            filled_fields += 1
        if snapshot.website:
            filled_fields += 1
        if snapshot.description:
            filled_fields += 1
        if snapshot.address and snapshot.address.city:
            filled_fields += 1
        if snapshot.address and snapshot.address.country:
            filled_fields += 1

        return filled_fields / total_fields


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points in kilometres"""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(a))
