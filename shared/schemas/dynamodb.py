"""catch-train Single-Table DynamoDB Design.

Key schema:
- Primary index: pk (partition key), sk (sort key)
- Global Secondary Index 1: gsi1pk, gsi1sk
- TTL attribute: ttl
"""

from __future__ import annotations

import os
from typing import Any, Literal, NotRequired, TypeAlias, TypedDict

PROJECT_NAME = "catch-train"
AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
DYNAMODB_TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME", "catch-train")

JourneyStatus: TypeAlias = Literal[
    "PLANNED",
    "ACTIVE",
    "AT_RISK",
    "RECOVERING",
    "COMPLETED",
    "CANCELLED",
]

LegStatus: TypeAlias = Literal[
    "SCHEDULED",
    "RUNNING",
    "DELAYED",
    "ARRIVED",
    "CANCELLED",
    "MISSED",
]

RiskLevel: TypeAlias = Literal["LOW", "MODERATE", "HIGH", "CRITICAL"]

RiskRecommendation: TypeAlias = Literal[
    "PROCEED",
    "MONITOR",
    "PREPARE_PLAN_B",
    "SWITCH_NOW",
]

FogSeverity: TypeAlias = Literal["NONE", "LIGHT", "MODERATE", "DENSE"]

AlertType: TypeAlias = Literal[
    "CONNECTION_RISK",
    "FOG_DELAY",
    "PLATFORM_CHANGE",
    "MISSED_CONNECTION",
    "PLAN_B_READY",
    "SYSTEM",
]

AlertSeverity: TypeAlias = Literal["INFO", "WARNING", "CRITICAL"]

AlertStatus: TypeAlias = Literal[
    "TRIGGERED",
    "ACKNOWLEDGED",
    "ESCALATED",
    "RESOLVED",
    "EXPIRED",
]

NotificationChannel: TypeAlias = Literal["WS", "PUSH", "SMS", "EMAIL", "CIRCLE"]

PlanBStrategy: TypeAlias = Literal[
    "ALTERNATE_TRAIN",
    "REROUTE_HUB",
    "MULTI_MODAL",
    "WAIT_NEXT",
]

PlanBStatus: TypeAlias = Literal[
    "PROPOSED",
    "SELECTED",
    "BOOKED",
    "REJECTED",
    "EXPIRED",
]

TrainOperationalStatus: TypeAlias = Literal[
    "ON_TIME",
    "DELAYED",
    "HELD",
    "TERMINATED",
    "CANCELLED",
]

TelemetrySource: TypeAlias = Literal[
    "RAILCORE",
    "RAILRADAR",
    "NTES",
    "GPS",
    "SIM",
    "SIMULATOR",
    "CACHE",
    "MANUAL",
]

CongestionLevel: TypeAlias = Literal["CLEAR", "MODERATE", "HEAVY", "BLOCKED"]

SharePermission: TypeAlias = Literal[
    "VIEW_STATUS",
    "VIEW_LOCATION",
    "RECEIVE_ALERTS",
    "ACKNOWLEDGE_ALERTS",
]

DynamoEntityType: TypeAlias = Literal[
    "JOURNEY",
    "LEG_INDEX",
    "LATEST_RISK",
    "ALERT",
    "PLAN_B",
    "TRAIN_STATE",
    "TELEMETRY_PING",
    "SECTION_EVENT",
    "STATION_LAYOUT",
    "SHARE_LINK",
    "WEBSOCKET_CONN",
    "EVENT_DEDUPE",
]

SeatAvailability: TypeAlias = Literal["AVAILABLE", "LIMITED", "WAITLIST", "UNKNOWN"]
PlanBMode: TypeAlias = Literal["RAIL", "BUS", "CAB", "WALK"]
TrackType: TypeAlias = Literal["MAIN", "LOOP", "TERMINAL"]
FacilityType: TypeAlias = Literal[
    "FOOT_OVER_BRIDGE",
    "SUBWAY",
    "ESCALATOR",
    "ELEVATOR",
    "EXIT",
    "WAITING_ROOM",
    "HELP_DESK",
]


def pad_two_digits(value: int | str) -> str:
    """Zero-pad an integer or string to at least two characters."""
    raw = str(value) if isinstance(value, int) else value.strip()
    return raw.rjust(2, "0")


class PK:
    """Partition key (pk) builders for the catch-train single-table design."""

    @staticmethod
    def journey(jrn: str) -> str:
        return f"JOURNEY#{jrn}"

    @staticmethod
    def train(train_no: str, date: str) -> str:
        return f"TRAIN#{train_no}#{date}"

    @staticmethod
    def section(section_id: str) -> str:
        return f"SECTION#{section_id}"

    @staticmethod
    def station(station_code: str) -> str:
        return f"STATION#{station_code.upper()}"

    @staticmethod
    def share(token: str) -> str:
        return f"SHARE#{token}"

    @staticmethod
    def event(event_id: str) -> str:
        return f"EVENT#{event_id}"


class SK:
    """Sort key (sk) builders for the catch-train single-table design."""

    @staticmethod
    def meta() -> Literal["META"]:
        return "META"

    @staticmethod
    def leg(leg_index: int | str) -> str:
        return f"LEG#{pad_two_digits(leg_index)}"

    @staticmethod
    def risk_latest() -> Literal["RISK#LATEST"]:
        return "RISK#LATEST"

    @staticmethod
    def alert(alert_id: str) -> str:
        return f"ALERT#{alert_id}"

    @staticmethod
    def plan_b(rank: int | str) -> str:
        return f"PLANB#{pad_two_digits(rank)}"

    @staticmethod
    def state_latest() -> Literal["STATE#LATEST"]:
        return "STATE#LATEST"

    @staticmethod
    def ping(iso_ts: str) -> str:
        return f"PING#{iso_ts}"

    @staticmethod
    def congestion_latest() -> Literal["CONGESTION#LATEST"]:
        return "CONGESTION#LATEST"

    @staticmethod
    def layout() -> Literal["LAYOUT"]:
        return "LAYOUT"

    @staticmethod
    def conn(conn_id: str) -> str:
        return f"CONN#{conn_id}"


class GSI1PK:
    """GSI1 partition key (gsi1pk) builders for secondary access patterns."""

    @staticmethod
    def user(user_id: str) -> str:
        return f"USER#{user_id}"

    @staticmethod
    def train(train_no: str, date: str) -> str:
        return f"TRAIN#{train_no}#{date}"

    @staticmethod
    def journey(jrn: str) -> str:
        return f"JOURNEY#{jrn}"

    @staticmethod
    def conn(conn_id: str) -> str:
        return f"CONN#{conn_id}"

    @staticmethod
    def alert_status(status: AlertStatus) -> str:
        return f"ALERT_STATUS#{status}"


class GSI1SK:
    """GSI1 sort key (gsi1sk) builders for secondary access patterns."""

    @staticmethod
    def journey(jrn: str, created_at: str | None = None) -> str:
        return f"CREATED#{created_at}#JOURNEY#{jrn}" if created_at else f"JOURNEY#{jrn}"

    @staticmethod
    def leg(jrn: str, leg_index: int | str) -> str:
        return f"JOURNEY#{jrn}#LEG#{pad_two_digits(leg_index)}"

    @staticmethod
    def share(token: str) -> str:
        return f"SHARE#{token}"

    @staticmethod
    def alert(triggered_at: str, alert_id: str) -> str:
        return f"TRIGGERED#{triggered_at}#ALERT#{alert_id}"


class EstimatedCost(TypedDict):
    amount: float
    currency: str


class Coordinates(TypedDict):
    x: float
    y: float


class BaseDynamoItem(TypedDict):
    pk: str
    sk: str
    gsi1pk: NotRequired[str]
    gsi1sk: NotRequired[str]
    entityType: DynamoEntityType
    createdAt: str
    updatedAt: str
    ttl: NotRequired[int]


class JourneyLegSummary(TypedDict):
    legIndex: int
    trainNo: str
    trainName: NotRequired[str]
    serviceDate: str
    fromStationCode: str
    toStationCode: str
    scheduledDeparture: str
    scheduledArrival: str
    platform: NotRequired[str]
    coach: NotRequired[str]
    seat: NotRequired[str]
    pnr: NotRequired[str]


class JourneyPreferences(TypedDict, total=False):
    maxTransfers: int
    preferSameStation: bool
    mobilityAssistance: bool
    autoGeneratePlanB: bool
    notifyChannels: list[NotificationChannel]


class JourneyItem(BaseDynamoItem):
    entityType: Literal["JOURNEY"]
    gsi1pk: str
    gsi1sk: str
    journeyId: str
    userId: str
    title: NotRequired[str]
    status: JourneyStatus
    originStationCode: str
    destinationStationCode: str
    departureTime: str
    arrivalTime: str
    legCount: int
    legs: list[JourneyLegSummary]
    passengerCount: int
    preferences: NotRequired[JourneyPreferences]
    activePlanBRank: NotRequired[int]
    bookingRef: NotRequired[str]
    completedAt: NotRequired[str]


class LegIndexItem(BaseDynamoItem):
    entityType: Literal["LEG_INDEX"]
    gsi1pk: str
    gsi1sk: str
    journeyId: str
    legIndex: int
    trainNo: str
    trainName: NotRequired[str]
    serviceDate: str
    fromStationCode: str
    toStationCode: str
    scheduledDeparture: str
    scheduledArrival: str
    estimatedDeparture: NotRequired[str]
    estimatedArrival: NotRequired[str]
    departurePlatform: NotRequired[str]
    arrivalPlatform: NotRequired[str]
    coach: NotRequired[str]
    seat: NotRequired[str]
    pnr: NotRequired[str]
    sectionIds: NotRequired[list[str]]
    status: LegStatus


class RiskFactor(TypedDict):
    code: str
    description: str
    impactMinutes: float
    weight: float


class LatestRiskItem(BaseDynamoItem):
    entityType: Literal["LATEST_RISK"]
    journeyId: str
    evaluatedAt: str
    overallRiskLevel: RiskLevel
    missProbability: float
    riskScore: float
    criticalLegIndex: NotRequired[int]
    nextLegIndex: NotRequired[int]
    connectionStationCode: NotRequired[str]
    scheduledBufferMinutes: float
    projectedBufferMinutes: float
    requiredTransferMinutes: float
    inboundDelayMinutes: float
    fogSeverity: NotRequired[FogSeverity]
    factors: list[RiskFactor]
    recommendation: RiskRecommendation
    correlationId: NotRequired[str]


class AlertItem(BaseDynamoItem):
    entityType: Literal["ALERT"]
    journeyId: str
    alertId: str
    legIndex: NotRequired[int]
    type: AlertType
    severity: AlertSeverity
    status: AlertStatus
    escalationLevel: int
    title: str
    message: str
    channels: list[NotificationChannel]
    triggeredAt: str
    acknowledgedAt: NotRequired[str]
    acknowledgedBy: NotRequired[str]
    escalatedAt: NotRequired[str]
    resolvedAt: NotRequired[str]
    metadata: NotRequired[dict[str, Any]]


class PlanBLeg(TypedDict):
    legIndex: int
    mode: PlanBMode
    trainNo: NotRequired[str]
    serviceDate: NotRequired[str]
    operator: NotRequired[str]
    fromStationCode: str
    toStationCode: str
    departureTime: str
    arrivalTime: str
    platform: NotRequired[str]
    estimatedDelayMinutes: NotRequired[float]


class PlanBItem(BaseDynamoItem):
    entityType: Literal["PLAN_B"]
    journeyId: str
    planId: str
    rank: int
    strategy: PlanBStrategy
    status: PlanBStatus
    summary: str
    legs: list[PlanBLeg]
    totalDurationMinutes: float
    arrivalDeltaMinutes: float
    confidenceScore: float
    estimatedCost: NotRequired[EstimatedCost]
    seatAvailability: NotRequired[SeatAvailability]
    bookingRef: NotRequired[str]
    generatedAt: str
    expiresAt: NotRequired[str]


class TrainStateItem(BaseDynamoItem):
    entityType: Literal["TRAIN_STATE"]
    trainNo: str
    serviceDate: str
    trainName: NotRequired[str]
    currentStationCode: NotRequired[str]
    nextStationCode: NotRequired[str]
    currentSectionId: NotRequired[str]
    delayMinutes: float
    speedKmph: NotRequired[float]
    latitude: NotRequired[float]
    longitude: NotRequired[float]
    fogZone: bool
    visibilityMeters: NotRequired[float]
    status: TrainOperationalStatus
    lastPingAt: str
    source: TelemetrySource


class TelemetryPingItem(BaseDynamoItem):
    entityType: Literal["TELEMETRY_PING"]
    trainNo: str
    serviceDate: str
    isoTs: str
    stationCode: NotRequired[str]
    sectionId: NotRequired[str]
    delayMinutes: float
    speedKmph: NotRequired[float]
    latitude: NotRequired[float]
    longitude: NotRequired[float]
    visibilityMeters: NotRequired[float]
    fogSeverity: NotRequired[FogSeverity]
    platform: NotRequired[str]
    source: TelemetrySource
    rawPayload: NotRequired[dict[str, Any]]


class SectionEventItem(BaseDynamoItem):
    entityType: Literal["SECTION_EVENT"]
    sectionId: str
    sectionName: NotRequired[str]
    fromStationCode: str
    toStationCode: str
    congestionLevel: CongestionLevel
    fogSeverity: FogSeverity
    visibilityMeters: NotRequired[float]
    averageDelayMinutes: float
    affectedTrainNos: list[str]
    reportedAt: str
    estimatedClearAt: NotRequired[str]
    cause: NotRequired[str]


class StationPlatform(TypedDict):
    platformNumber: str
    trackType: NotRequired[TrackType]
    accessible: bool
    amenities: list[str]
    coordinates: NotRequired[Coordinates]


class PlatformTransferEdge(TypedDict):
    fromPlatform: str
    toPlatform: str
    walkMinutes: float
    distanceMeters: float
    hasEscalator: bool
    hasLift: bool
    stepFree: bool


class StationFacility(TypedDict):
    id: str
    type: FacilityType
    label: str
    platformsServed: list[str]
    coordinates: NotRequired[Coordinates]


class StationLayoutItem(BaseDynamoItem):
    entityType: Literal["STATION_LAYOUT"]
    stationCode: str
    stationName: str
    city: NotRequired[str]
    platforms: list[StationPlatform]
    transferMatrix: list[PlatformTransferEdge]
    facilities: list[StationFacility]
    defaultTransferMinutes: float
    layoutVersion: str


class ShareLinkItem(BaseDynamoItem):
    entityType: Literal["SHARE_LINK"]
    gsi1pk: str
    gsi1sk: str
    token: str
    journeyId: str
    createdBy: str
    recipientLabel: NotRequired[str]
    permissions: list[SharePermission]
    active: bool
    expiresAt: str
    revokedAt: NotRequired[str]
    lastAccessedAt: NotRequired[str]


class WebSocketConnItem(BaseDynamoItem):
    entityType: Literal["WEBSOCKET_CONN"]
    gsi1pk: str
    gsi1sk: str
    journeyId: str
    connId: str
    userId: NotRequired[str]
    shareToken: NotRequired[str]
    connectedAt: str
    lastHeartbeatAt: NotRequired[str]
    userAgent: NotRequired[str]


class EventDedupeItem(BaseDynamoItem):
    entityType: Literal["EVENT_DEDUPE"]
    eventId: str
    detailType: str
    consumer: str
    processedAt: str
    correlationId: NotRequired[str]


CatchTrainDynamoItem: TypeAlias = (
    JourneyItem
    | LegIndexItem
    | LatestRiskItem
    | AlertItem
    | PlanBItem
    | TrainStateItem
    | TelemetryPingItem
    | SectionEventItem
    | StationLayoutItem
    | ShareLinkItem
    | WebSocketConnItem
    | EventDedupeItem
)
