from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

NoticeType = Literal["PLATFORM_CHANGE", "CANCELLATION", "RESCHEDULE"]


@dataclass(slots=True)
class RailwayNotice:
    """Official railway operational notice for a train service."""

    train_no: str
    service_date: str
    type: NoticeType
    message: str
    issued_at: str  # ISO 8601 UTC
    station_code: str | None = None
    old_platform: str | None = None
    new_platform: str | None = None


@runtime_checkable
class NoticePort(Protocol):
    """Port for retrieving active railway notices for a train service."""

    def get_active_notices(self, train_no: str, service_date: str) -> list[RailwayNotice]:
        """Return active notices for the given train number and service date."""
        ...
