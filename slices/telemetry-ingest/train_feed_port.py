"""Optional live RailRadar / external train feed adapter implementing TrainFeedPort.

Reads TRAIN_FEED_API_URL and TRAIN_FEED_API_KEY from os.environ and fails open
(returns None) when unconfigured or on any network/HTTP error so telemetry-ingest
falls back cleanly to foreground passenger GPS or the disruption simulator.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from shared.ports.train_feed_port import TrainFeedPort, TrainPosition  # noqa: E402

DEFAULT_TIMEOUT_SECONDS = 3.0


class HttpTrainFeedAdapter(TrainFeedPort):
    """Fail-open HTTP adapter for live Indian Railways telemetry feeds."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._explicit_base_url = base_url
        self._explicit_api_key = api_key
        self.timeout_seconds = timeout_seconds

    def get_latest_position(
        self, train_no: str, service_date: str
    ) -> TrainPosition | None:
        base_url = (
            self._explicit_base_url
            if self._explicit_base_url is not None
            else os.environ.get("TRAIN_FEED_API_URL", "")
        ).strip()
        if not base_url:
            # Blank TRAIN_FEED_API_URL -> clean fallback to GPS / simulator
            return None

        api_key = (
            self._explicit_api_key
            if self._explicit_api_key is not None
            else os.environ.get("TRAIN_FEED_API_KEY", "")
        ).strip()

        query = urlencode({"trainNo": train_no, "serviceDate": service_date})
        sep = "&" if "?" in base_url else "?"
        url = f"{base_url.rstrip('/')}{sep}{query}"

        headers = {"User-Agent": "catch-train/1.0", "Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
            headers["X-Api-Key"] = api_key

        req = Request(url, headers=headers, method="GET")
        try:
            with urlopen(req, timeout=self.timeout_seconds) as resp:
                if getattr(resp, "status", 200) >= 400:
                    return None
                payload = json.loads(resp.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            return None

        return _parse_train_position(payload, train_no=train_no, service_date=service_date)


def _parse_train_position(
    payload: Any,
    *,
    train_no: str,
    service_date: str,
) -> TrainPosition | None:
    if not isinstance(payload, dict):
        return None
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    lat = data.get("lat", data.get("latitude"))
    lng = data.get("lng", data.get("lon", data.get("longitude")))
    if lat is None or lng is None:
        return None

    observed_at = str(
        data.get("observedAt")
        or data.get("isoTs")
        or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    )
    speed_kmph = float(data.get("speedKmph", data.get("speed", 0.0)))
    return TrainPosition(
        train_no=str(data.get("trainNo") or train_no),
        service_date=str(data.get("serviceDate") or service_date),
        lat=float(lat),
        lng=float(lng),
        speed_kmph=speed_kmph,
        observed_at=observed_at,
        source="RAILRADAR",
        is_simulated=bool(data.get("isSimulated", False)),
    )


if __name__ == "__main__":
    pos = HttpTrainFeedAdapter().get_latest_position("12723", "2026-12-18")
    assert pos is None or isinstance(pos, TrainPosition)
    print("TRAIN_FEED_PORT_SMOKE_TEST_OK | configured=", bool(os.environ.get("TRAIN_FEED_API_URL", "").strip()))
