"""Live Indian Railways train feed adapter implementing TrainFeedPort.

Supports RailCore (X-RailCore-Key) and RailRadar (Authorization: Bearer) via
shared/ports/indian_railways_feed.py using TRAIN_FEED_API_URL and TRAIN_FEED_API_KEY.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from shared.ports.indian_railways_feed import fetch_train_live_position  # noqa: E402
from shared.ports.train_feed_port import TrainFeedPort, TrainPosition  # noqa: E402

DEFAULT_TIMEOUT_SECONDS = 5.0


class HttpTrainFeedAdapter(TrainFeedPort):
    """Fail-open TrainFeedPort implementation for RailCore / RailRadar."""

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
        snapshot = fetch_train_live_position(
            train_no=train_no,
            service_date=service_date,
            base_url=self._explicit_base_url,
            api_key=self._explicit_api_key,
            timeout_seconds=self.timeout_seconds,
        )
        if snapshot is None:
            return None
        return TrainPosition(
            train_no=snapshot["trainNo"],
            service_date=snapshot["serviceDate"],
            lat=float(snapshot["lat"]),
            lng=float(snapshot["lng"]),
            speed_kmph=float(snapshot["speedKmph"]),
            observed_at=str(snapshot["observedAt"]),
            source=snapshot["source"],
            is_simulated=bool(snapshot["isSimulated"]),
        )


if __name__ == "__main__":
    pos = HttpTrainFeedAdapter().get_latest_position("12723", "2026-12-21")
    assert pos is None or isinstance(pos, TrainPosition)
    print("TRAIN_FEED_PORT_SMOKE_TEST_OK | configured=", bool(os.environ.get("TRAIN_FEED_API_KEY", "").strip()))
