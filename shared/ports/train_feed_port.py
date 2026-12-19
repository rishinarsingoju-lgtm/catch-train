from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from shared.schemas.dynamodb import TelemetrySource


@dataclass(slots=True)
class TrainPosition:
    """Latest observed or simulated train position telemetry."""

    train_no: str
    service_date: str  # YYYY-MM-DD (originating date)
    lat: float
    lng: float
    speed_kmph: float
    observed_at: str  # ISO 8601 UTC
    source: TelemetrySource
    is_simulated: bool


@runtime_checkable
class TrainFeedPort(Protocol):
    """Port for fetching the latest live or simulated train position."""

    def get_latest_position(
        self, train_no: str, service_date: str
    ) -> TrainPosition | None:
        """Return the latest position snapshot for a train on a given service date."""
        ...
