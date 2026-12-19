"""HTTP REST API and WebSocket contract schemas for catch-train."""

from __future__ import annotations

from typing import Any, Generic, Literal, NotRequired, TypeAlias, TypedDict, TypeVar

from shared.schemas.dynamodb import (
    AlertSeverity,
    AlertStatus,
    AlertType,
    EstimatedCost,
    FogSeverity,
    JourneyLegSummary,
    JourneyPreferences,
    JourneyStatus,
    LegStatus,
    NotificationChannel,
    PlanBLeg,
    PlanBStatus,
    PlanBStrategy,
    PlatformTransferEdge,
    RiskFactor,
    RiskLevel,
    RiskRecommendation,
    SeatAvailability,
    StationFacility,
    StationPlatform,
    TelemetrySource,
    TrainOperationalStatus,
)

# ============================================================================
# Common API Envelope & Error Types
# ============================================================================


class ApiErrorDetail(TypedDict):
    field: NotRequired[str]
    issue: str


class ApiErrorBody(TypedDict):
    code: str
    message: str
    requestId: NotRequired[str]
    details: NotRequired[list[ApiErrorDetail]]


class ApiErrorResponse(TypedDict):
    error: ApiErrorBody


class PaginationParams(TypedDict, total=False):
    limit: int
    cursor: str


class PaginatedMeta(TypedDict):
    count: int
    nextCursor: NotRequired[str]


# ============================================================================
# /api/v1/journeys
# ============================================================================


class JourneyLegInput(TypedDict):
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


class JourneyLegDto(JourneyLegSummary):
    status: LegStatus
    estimatedDeparture: NotRequired[str]
    estimatedArrival: NotRequired[str]
    departurePlatform: NotRequired[str]
    arrivalPlatform: NotRequired[str]
    delayMinutes: NotRequired[float]


class JourneyDto(TypedDict):
    journeyId: str
    userId: str
    title: NotRequired[str]
    status: JourneyStatus
    originStationCode: str
    destinationStationCode: str
    departureTime: str
    arrivalTime: str
    passengerCount: int
    legs: list[JourneyLegDto]
    preferences: NotRequired[JourneyPreferences]
    activePlanBRank: NotRequired[int]
    bookingRef: NotRequired[str]
    createdAt: str
    updatedAt: str
    completedAt: NotRequired[str]


class CreateJourneyRequest(TypedDict):
    """POST /api/v1/journeys"""

    userId: str
    title: NotRequired[str]
    passengerCount: NotRequired[int]
    legs: list[JourneyLegInput]
    preferences: NotRequired[JourneyPreferences]


class CreateJourneyResponse(TypedDict):
    journey: JourneyDto


class ListJourneysQuery(PaginationParams, total=False):
    """GET /api/v1/journeys"""

    userId: str
    status: JourneyStatus


class ListJourneysResponse(TypedDict):
    journeys: list[JourneyDto]
    meta: PaginatedMeta


class GetJourneyResponse(TypedDict):
    """GET /api/v1/journeys/{id}"""

    journey: JourneyDto
    latestRisk: NotRequired[JourneyRiskDto | None]


class UpdateJourneyRequest(TypedDict, total=False):
    """PATCH /api/v1/journeys/{id}"""

    title: str
    status: JourneyStatus
    preferences: JourneyPreferences


class UpdateJourneyResponse(TypedDict):
    journey: JourneyDto


# ============================================================================
# /api/v1/journeys/{id}/risk
# ============================================================================


class JourneyRiskDto(TypedDict):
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


class GetJourneyRiskResponse(TypedDict):
    """GET /api/v1/journeys/{id}/risk"""

    risk: JourneyRiskDto


class EvaluateJourneyRiskRequest(TypedDict, total=False):
    """POST /api/v1/journeys/{id}/risk"""

    forceRefresh: bool
    simulatedDelayMinutes: float
    simulatedFogSeverity: FogSeverity


class EvaluateJourneyRiskResponse(TypedDict):
    risk: JourneyRiskDto
    triggeredAlertIds: list[str]


# ============================================================================
# /api/v1/journeys/{id}/alerts
# ============================================================================


class AlertDto(TypedDict):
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


class ListJourneyAlertsQuery(PaginationParams, total=False):
    """GET /api/v1/journeys/{id}/alerts"""

    status: AlertStatus
    severity: AlertSeverity


class ListJourneyAlertsResponse(TypedDict):
    journeyId: str
    alerts: list[AlertDto]
    meta: PaginatedMeta


AlertAction: TypeAlias = Literal["ACKNOWLEDGE", "ESCALATE", "RESOLVE"]


class UpdateJourneyAlertRequest(TypedDict):
    """PATCH /api/v1/journeys/{id}/alerts"""

    alertId: str
    action: AlertAction
    actorId: str
    viaChannel: NotRequired[NotificationChannel]
    reason: NotRequired[str]


class UpdateJourneyAlertResponse(TypedDict):
    alert: AlertDto


# ============================================================================
# /api/v1/journeys/{id}/alternatives
# ============================================================================


class PlanBAlternativeDto(TypedDict):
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


class ListJourneyAlternativesResponse(TypedDict):
    """GET /api/v1/journeys/{id}/alternatives"""

    journeyId: str
    alternatives: list[PlanBAlternativeDto]


class GenerateAlternativesRequest(TypedDict, total=False):
    """POST /api/v1/journeys/{id}/alternatives"""

    criticalLegIndex: int
    maxResults: int
    strategies: list[PlanBStrategy]
    preferSameStation: bool


class GenerateAlternativesResponse(TypedDict):
    journeyId: str
    generatedAt: str
    alternatives: list[PlanBAlternativeDto]


class SelectAlternativeRequest(TypedDict):
    """PATCH /api/v1/journeys/{id}/alternatives"""

    planId: str
    rank: int
    confirmBooking: NotRequired[bool]
    actorId: str


class SelectAlternativeResponse(TypedDict):
    alternative: PlanBAlternativeDto
    bookingRef: NotRequired[str]


# ============================================================================
# /api/v1/stations/{code}/layout
# ============================================================================


class StationLayoutDto(TypedDict):
    stationCode: str
    stationName: str
    city: NotRequired[str]
    platforms: list[StationPlatform]
    transferMatrix: list[PlatformTransferEdge]
    facilities: list[StationFacility]
    defaultTransferMinutes: float
    layoutVersion: str
    updatedAt: str


class GetStationLayoutQuery(TypedDict, total=False):
    """GET /api/v1/stations/{code}/layout"""

    fromPlatform: str
    toPlatform: str
    mobilityAssistance: bool


class RecommendedTransferRoute(TypedDict):
    fromPlatform: str
    toPlatform: str
    estimatedWalkMinutes: float
    distanceMeters: float
    stepFree: bool
    facilitiesUsed: list[str]


class GetStationLayoutResponse(TypedDict):
    layout: StationLayoutDto
    recommendedTransfer: NotRequired[RecommendedTransferRoute]


# ============================================================================
# /ws WebSocket Push & Client Messages
# ============================================================================

WsPushMessageType: TypeAlias = Literal[
    "SUBSCRIBED",
    "RISK_UPDATED",
    "ALERT_TRIGGERED",
    "ALERT_UPDATED",
    "PLATFORM_CHANGED",
    "PLAN_B_READY",
    "BOOKING_CONFIRMED",
    "TELEMETRY_UPDATED",
    "JOURNEY_COMPLETED",
    "PONG",
    "ERROR",
]

TType = TypeVar("TType", bound=WsPushMessageType)
TPayload = TypeVar("TPayload")


class BaseWsPushMessage(TypedDict, Generic[TType, TPayload]):
    type: TType
    journeyId: str
    timestamp: str
    correlationId: NotRequired[str]
    payload: TPayload


class WsSubscribedPayload(TypedDict):
    connId: str
    journeyStatus: JourneyStatus


class WsPlatformChangedPayload(TypedDict):
    legIndex: int
    trainNo: str
    serviceDate: str
    stationCode: str
    previousPlatform: NotRequired[str]
    newPlatform: str
    updatedTransferMinutes: NotRequired[float]
    stepFreeAvailable: NotRequired[bool]


class WsPlanBReadyPayload(TypedDict):
    triggerReason: str
    alternatives: list[PlanBAlternativeDto]


class WsBookingConfirmedPayload(TypedDict):
    planId: str
    rank: int
    bookingRef: str
    pnr: NotRequired[str]
    confirmedAt: str


class WsTelemetryUpdatedPayload(TypedDict):
    trainNo: str
    serviceDate: str
    stationCode: NotRequired[str]
    nextStationCode: NotRequired[str]
    delayMinutes: float
    speedKmph: NotRequired[float]
    fogZone: bool
    fogSeverity: NotRequired[FogSeverity]
    visibilityMeters: NotRequired[float]
    operationalStatus: TrainOperationalStatus
    source: TelemetrySource


FinalWsJourneyStatus: TypeAlias = Literal["COMPLETED", "CANCELLED"]


class WsJourneyCompletedPayload(TypedDict):
    finalStatus: FinalWsJourneyStatus
    completedAt: str
    totalDelayMinutes: float


class WsPongPayload(TypedDict):
    serverTime: str


class WsErrorPayload(TypedDict):
    code: str
    message: str


WsSubscribedMessage: TypeAlias = BaseWsPushMessage[
    Literal["SUBSCRIBED"], WsSubscribedPayload
]
WsRiskUpdatedMessage: TypeAlias = BaseWsPushMessage[
    Literal["RISK_UPDATED"], JourneyRiskDto
]
WsAlertTriggeredMessage: TypeAlias = BaseWsPushMessage[
    Literal["ALERT_TRIGGERED"], AlertDto
]
WsAlertUpdatedMessage: TypeAlias = BaseWsPushMessage[
    Literal["ALERT_UPDATED"], AlertDto
]
WsPlatformChangedMessage: TypeAlias = BaseWsPushMessage[
    Literal["PLATFORM_CHANGED"], WsPlatformChangedPayload
]
WsPlanBReadyMessage: TypeAlias = BaseWsPushMessage[
    Literal["PLAN_B_READY"], WsPlanBReadyPayload
]
WsBookingConfirmedMessage: TypeAlias = BaseWsPushMessage[
    Literal["BOOKING_CONFIRMED"], WsBookingConfirmedPayload
]
WsTelemetryUpdatedMessage: TypeAlias = BaseWsPushMessage[
    Literal["TELEMETRY_UPDATED"], WsTelemetryUpdatedPayload
]
WsJourneyCompletedMessage: TypeAlias = BaseWsPushMessage[
    Literal["JOURNEY_COMPLETED"], WsJourneyCompletedPayload
]
WsPongMessage: TypeAlias = BaseWsPushMessage[Literal["PONG"], WsPongPayload]
WsErrorMessage: TypeAlias = BaseWsPushMessage[Literal["ERROR"], WsErrorPayload]

WsPushMessage: TypeAlias = (
    WsSubscribedMessage
    | WsRiskUpdatedMessage
    | WsAlertTriggeredMessage
    | WsAlertUpdatedMessage
    | WsPlatformChangedMessage
    | WsPlanBReadyMessage
    | WsBookingConfirmedMessage
    | WsTelemetryUpdatedMessage
    | WsJourneyCompletedMessage
    | WsPongMessage
    | WsErrorMessage
)


class WsSubscribeMessage(TypedDict):
    action: Literal["SUBSCRIBE"]
    journeyId: str
    shareToken: NotRequired[str]


class WsPingMessage(TypedDict):
    action: Literal["PING"]
    journeyId: str


class WsAckAlertMessage(TypedDict):
    action: Literal["ACK_ALERT"]
    journeyId: str
    alertId: str
    actorId: str


WsClientMessage: TypeAlias = WsSubscribeMessage | WsPingMessage | WsAckAlertMessage
