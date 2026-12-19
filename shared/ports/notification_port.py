from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Literal, Mapping, Protocol, runtime_checkable

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TIER2_ALERTS_TOPIC_NAME = os.environ.get(
    "TIER2_ALERTS_TOPIC_NAME", "catch-train-tier2-alerts"
)
WEBSOCKET_API_ID = os.environ.get("WEBSOCKET_API_ID", "ugi06kiii8")


@dataclass(slots=True)
class PushPayload:
    """Tiered push notification payload for passenger alerting."""

    journey_id: str
    alert_id: str
    title: str
    message: str
    tier: Literal[1, 2, 3]


@runtime_checkable
class NotificationPort(Protocol):
    """Port for dispatching WebSocket and SNS push notifications."""

    def send_websocket_push(
        self, journey_id: str, payload: Mapping[str, Any]
    ) -> None:
        """Push a realtime JSON payload to active WebSocket connections for a journey."""
        ...

    def send_tier2_push(self, payload: PushPayload) -> None:
        """Publish a Tier-2 escalation notification to Amazon SNS."""
        ...
