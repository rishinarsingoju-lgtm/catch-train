"""Standard EventBridge domain event schemas for catch-train."""

from __future__ import annotations

import os
from typing import Any, Generic, Literal, NotRequired, TypeAlias, TypedDict, TypeVar

from shared.schemas.dynamodb import (
    AlertSeverity,
    AlertType,
    EstimatedCost,
    FogSeverity,
    JourneyLegSummary,
    JourneyPreferences,
    JourneyStatus,
    NotificationChannel,
    PlanBLeg,
    PlanBStrategy,
    RiskFactor,
    RiskLevel,
    RiskRecommendation,
    SeatAvailability,
    SharePermission,
    TelemetrySource,
    TrainOperationalStatus,
)

PROJECT_NAME = "catch-train"
AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")
EVENT_SOURCE = "catch-train"
EVENT_SCHEMA_VERSION = "1.0"

CatchTrainDetailType: TypeAlias = Literal[
    "JourneyCreated",
    "JourneyCompleted",
    "TelemetryIngested",
    "ConnectionRiskEvaluated",
    "AlertTriggered",
    "AlertAcknowledged",
    "AlertEscalated",
    "PlatformChanged",
    "PlanBGenerated",
    "BookingConfirmed",
    "JourneyShared",
]

FinalJourneyStatus: TypeAlias = Literal["COMPLETED", "CANCELLED"]

TDetailType = TypeVar("TDetailType", bound=CatchTrainDetailType)
TDetail = TypeVar("TDetail")
TJourneyId = TypeVar("TJourneyId", bound=str | None)


class EventBridgeEnvelope(TypedDict, Generic[TDetailType, TDetail, TJourneyId]):
    """Standard EventBridge envelope used across all catch-train domain events."""

    version: str
    eventId: str
    occurredAt: str
    correlationId: str
    journeyId: TJourneyId
    detailType: TDetailType
    detail: TDetail


class JourneyCreatedDetail(TypedDict):
    journeyId: str
    userId: str
    title: NotRequired[str]
    status: JourneyStatus
    originStationCode: str
    destinationStationCode: str
    departureTime: str
    arrivalTime: str
    passengerCount: int
    legs: list[JourneyLegSummary]
    preferences: NotRequired[JourneyPreferences]


class JourneyCompletedDetail(TypedDict):
    journeyId: str
    userId: str
    completedAt: str
    finalStatus: FinalJourneyStatus
    actualArrivalTime: NotRequired[str]
    totalDelayMinutes: float
    usedPlanBRank: NotRequired[int]
    legsCompleted: int


class TelemetryIngestedDetail(TypedDict):
    trainNo: str
    serviceDate: str
    isoTs: str
    stationCode: NotRequired[str]
    nextStationCode: NotRequired[str]
    sectionId: NotRequired[str]
    delayMinutes: float
    previousDelayMinutes: NotRequired[float]
    speedKmph: NotRequired[float]
    latitude: NotRequired[float]
    longitude: NotRequired[float]
    fogZone: bool
    fogSeverity: NotRequired[FogSeverity]
    visibilityMeters: NotRequired[float]
    platform: NotRequired[str]
    operationalStatus: TrainOperationalStatus
    source: TelemetrySource
    affectedJourneyIds: NotRequired[list[str]]


class ConnectionRiskEvaluatedDetail(TypedDict):
    journeyId: str
    evaluatedAt: str
    previousRiskLevel: NotRequired[RiskLevel]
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


class AlertTriggeredDetail(TypedDict):
    journeyId: str
    alertId: str
    legIndex: NotRequired[int]
    type: AlertType
    severity: AlertSeverity
    title: str
    message: str
    channels: list[NotificationChannel]
    triggeredAt: str
    escalationLevel: int
    metadata: NotRequired[dict[str, Any]]


class AlertAcknowledgedDetail(TypedDict):
    journeyId: str
    alertId: str
    acknowledgedAt: str
    acknowledgedBy: str
    viaChannel: NotRequired[NotificationChannel]
    note: NotRequired[str]


class AlertEscalatedDetail(TypedDict):
    journeyId: str
    alertId: str
    previousEscalationLevel: int
    newEscalationLevel: int
    escalatedAt: str
    reason: str
    targetChannels: list[NotificationChannel]
    notifiedRecipients: NotRequired[list[str]]


class PlatformChangedDetail(TypedDict):
    journeyId: str
    legIndex: int
    trainNo: str
    serviceDate: str
    stationCode: str
    previousPlatform: NotRequired[str]
    newPlatform: str
    detectedAt: str
    updatedTransferMinutes: NotRequired[float]
    stepFreeAvailable: NotRequired[bool]
    source: TelemetrySource


class PlanBOptionSummary(TypedDict):
    planId: str
    rank: int
    strategy: PlanBStrategy
    summary: str
    legs: list[PlanBLeg]
    totalDurationMinutes: float
    arrivalDeltaMinutes: float
    confidenceScore: float
    estimatedCost: NotRequired[EstimatedCost]
    seatAvailability: NotRequired[SeatAvailability]


class PlanBGeneratedDetail(TypedDict):
    journeyId: str
    generatedAt: str
    triggerReason: str
    criticalLegIndex: NotRequired[int]
    options: list[PlanBOptionSummary]
    expiresAt: NotRequired[str]


class BookingConfirmedDetail(TypedDict):
    journeyId: str
    planId: str
    rank: int
    bookingRef: str
    pnr: NotRequired[str]
    confirmedAt: str
    confirmedBy: str
    totalCharged: NotRequired[EstimatedCost]
    legs: list[PlanBLeg]


class JourneySharedDetail(TypedDict):
    journeyId: str
    token: str
    createdBy: str
    recipientLabel: NotRequired[str]
    permissions: list[SharePermission]
    shareUrl: NotRequired[str]
    expiresAt: str
    sharedAt: str


JourneyCreatedEvent: TypeAlias = EventBridgeEnvelope[
    Literal["JourneyCreated"], JourneyCreatedDetail, str
]
JourneyCompletedEvent: TypeAlias = EventBridgeEnvelope[
    Literal["JourneyCompleted"], JourneyCompletedDetail, str
]
TelemetryIngestedEvent: TypeAlias = EventBridgeEnvelope[
    Literal["TelemetryIngested"], TelemetryIngestedDetail, str | None
]
ConnectionRiskEvaluatedEvent: TypeAlias = EventBridgeEnvelope[
    Literal["ConnectionRiskEvaluated"], ConnectionRiskEvaluatedDetail, str
]
AlertTriggeredEvent: TypeAlias = EventBridgeEnvelope[
    Literal["AlertTriggered"], AlertTriggeredDetail, str
]
AlertAcknowledgedEvent: TypeAlias = EventBridgeEnvelope[
    Literal["AlertAcknowledged"], AlertAcknowledgedDetail, str
]
AlertEscalatedEvent: TypeAlias = EventBridgeEnvelope[
    Literal["AlertEscalated"], AlertEscalatedDetail, str
]
PlatformChangedEvent: TypeAlias = EventBridgeEnvelope[
    Literal["PlatformChanged"], PlatformChangedDetail, str
]
PlanBGeneratedEvent: TypeAlias = EventBridgeEnvelope[
    Literal["PlanBGenerated"], PlanBGeneratedDetail, str
]
BookingConfirmedEvent: TypeAlias = EventBridgeEnvelope[
    Literal["BookingConfirmed"], BookingConfirmedDetail, str
]
JourneySharedEvent: TypeAlias = EventBridgeEnvelope[
    Literal["JourneyShared"], JourneySharedDetail, str
]

CatchTrainEvent: TypeAlias = (
    JourneyCreatedEvent
    | JourneyCompletedEvent
    | TelemetryIngestedEvent
    | ConnectionRiskEvaluatedEvent
    | AlertTriggeredEvent
    | AlertAcknowledgedEvent
    | AlertEscalatedEvent
    | PlatformChangedEvent
    | PlanBGeneratedEvent
    | BookingConfirmedEvent
    | JourneySharedEvent
)

CatchTrainEventDetail: TypeAlias = (
    JourneyCreatedDetail
    | JourneyCompletedDetail
    | TelemetryIngestedDetail
    | ConnectionRiskEvaluatedDetail
    | AlertTriggeredDetail
    | AlertAcknowledgedDetail
    | AlertEscalatedDetail
    | PlatformChangedDetail
    | PlanBGeneratedDetail
    | BookingConfirmedDetail
    | JourneySharedDetail
)


class CatchTrainEventDetailMap(TypedDict):
    JourneyCreated: JourneyCreatedDetail
    JourneyCompleted: JourneyCompletedDetail
    TelemetryIngested: TelemetryIngestedDetail
    ConnectionRiskEvaluated: ConnectionRiskEvaluatedDetail
    AlertTriggered: AlertTriggeredDetail
    AlertAcknowledged: AlertAcknowledgedDetail
    AlertEscalated: AlertEscalatedDetail
    PlatformChanged: PlatformChangedDetail
    PlanBGenerated: PlanBGeneratedDetail
    BookingConfirmed: BookingConfirmedDetail
    JourneyShared: JourneySharedDetail


def create_event_envelope(
    event_id: str,
    occurred_at: str,
    correlation_id: str,
    journey_id: str | None,
    detail_type: CatchTrainDetailType,
    detail: CatchTrainEventDetail,
    version: str | None = None,
) -> EventBridgeEnvelope[CatchTrainDetailType, CatchTrainEventDetail, str | None]:
    """Build a standard catch-train EventBridge envelope dictionary."""
    return {
        "version": EVENT_SCHEMA_VERSION if version is None else version,
        "eventId": event_id,
        "occurredAt": occurred_at,
        "correlationId": correlation_id,
        "journeyId": journey_id,
        "detailType": detail_type,
        "detail": detail,
    }
