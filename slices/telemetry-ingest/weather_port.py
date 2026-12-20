"""Open-Meteo HTTP adapter implementing WeatherPort using Python stdlib only."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from shared.ports.weather_port import WeatherPort, WeatherSnapshot  # noqa: E402

DEFAULT_OPEN_METEO_BASE_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_QUERY = "?latitude={lat}&longitude={lng}&hourly=visibility&forecast_days=1&timezone=Asia%2FKolkata"
DEFAULT_TIMEOUT_SECONDS = 3.0
IST_TZ = timezone(timedelta(hours=5, minutes=30))


def _build_forecast_url(lat: float, lng: float, base_url: str | None = None) -> str:
    base = (
        base_url
        if base_url is not None
        else os.environ.get("OPEN_METEO_BASE_URL", DEFAULT_OPEN_METEO_BASE_URL)
    ).strip() or DEFAULT_OPEN_METEO_BASE_URL
    base = base.rstrip("/")
    return f"{base}{OPEN_METEO_QUERY.format(lat=float(lat), lng=float(lng))}"


def compute_fog_risk_score(visibility_meters: float) -> float:
    """Map visibility in meters to a normalized fog risk score in [0.0, 1.0].

    - < 200m: high risk (0.80 - 1.00)
    - 200 - 1000m: moderate risk (0.35 - 0.79)
    - > 1000m: low risk (0.00 - 0.34)
    """
    vis = max(0.0, float(visibility_meters))
    if vis < 200.0:
        # 0m -> 1.0, 200m -> 0.80
        return round(1.0 - (vis / 200.0) * 0.20, 3)
    if vis <= 1000.0:
        # 200m -> 0.79, 1000m -> 0.35
        return round(0.79 - ((vis - 200.0) / 800.0) * 0.44, 3)
    # > 1000m -> 0.34 tapering down to 0.0 at >= 5000m
    taper = max(0.0, 1.0 - ((vis - 1000.0) / 4000.0))
    return round(0.34 * taper, 3)


def _select_nearest_hour_visibility(
    payload: dict[str, Any],
    *,
    now_utc: datetime | None = None,
) -> tuple[float, str] | None:
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    visibilities = hourly.get("visibility") or []
    if not times or not visibilities:
        return None

    ref_ist = (now_utc or datetime.now(timezone.utc)).astimezone(IST_TZ)
    best_idx: int | None = None
    best_delta: float | None = None

    for idx, (ts_raw, vis_raw) in enumerate(zip(times, visibilities)):
        if vis_raw is None:
            continue
        try:
            dt = datetime.fromisoformat(str(ts_raw))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=IST_TZ)
        except ValueError:
            continue
        delta = abs((dt - ref_ist).total_seconds())
        if best_delta is None or delta < best_delta:
            best_delta = delta
            best_idx = idx

    if best_idx is None:
        return None

    vis_val = float(visibilities[best_idx])
    obs_utc = (
        datetime.fromisoformat(str(times[best_idx]))
        .replace(tzinfo=IST_TZ)
        .astimezone(timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )
    return vis_val, obs_utc


class OpenMeteoWeatherAdapter(WeatherPort):
    """Fail-open WeatherPort implementation backed by Open-Meteo."""

    def __init__(self, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self.timeout_seconds = timeout_seconds

    def get_visibility(self, lat: float, lng: float) -> WeatherSnapshot | None:
        url = _build_forecast_url(lat, lng)
        req = Request(
            url,
            headers={"User-Agent": "catch-train/1.0"},
            method="GET",
        )
        try:
            with urlopen(req, timeout=self.timeout_seconds) as resp:
                if getattr(resp, "status", 200) >= 400:
                    return None
                raw_bytes = resp.read()
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            return None

        selected = _select_nearest_hour_visibility(payload)
        if selected is None:
            return None

        visibility_meters, observed_at = selected
        return WeatherSnapshot(
            visibility_meters=round(visibility_meters, 1),
            fog_risk_score=compute_fog_risk_score(visibility_meters),
            observed_at=observed_at,
        )


def fetch_open_meteo_visibility(
    lat: float,
    lng: float,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> WeatherSnapshot | None:
    """Convenience function to fetch Open-Meteo visibility and fogRiskScore."""
    return OpenMeteoWeatherAdapter(timeout_seconds=timeout_seconds).get_visibility(
        lat, lng
    )


if __name__ == "__main__":
    snap = fetch_open_meteo_visibility(17.4344, 78.5013)
    print("OPEN_METEO_SMOKE_TEST:", snap)
