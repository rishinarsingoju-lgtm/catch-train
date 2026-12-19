from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(slots=True)
class WeatherSnapshot:
    """Point-in-time visibility and fog risk observation."""

    visibility_meters: int | float
    fog_risk_score: float  # 0 (clear) to 1 (dense fog)
    observed_at: str  # ISO 8601 UTC


@runtime_checkable
class WeatherPort(Protocol):
    """Port for querying weather visibility and fog risk near coordinates."""

    def get_visibility(self, lat: float, lng: float) -> WeatherSnapshot | None:
        """Return current visibility and fog risk score at (lat, lng)."""
        ...
