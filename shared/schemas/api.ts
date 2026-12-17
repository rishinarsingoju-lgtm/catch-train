import type {
  AlertSeverity,
  AlertStatus,
  AlertType,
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
  StationFacility,
  StationPlatform,
  TelemetrySource,
  TrainOperationalStatus,
} from './dynamodb';

// ============================================================================
// Common API Envelope & Error Types
// ============================================================================

export interface ApiErrorDetail {
  field?: string;
  issue: string;
}

export interface ApiErrorResponse {
  error: {
    code: string;
    message: string;
    requestId?: string;
    details?: ApiErrorDetail[];
  };
}

export interface PaginationParams {
  limit?: number;
  cursor?: string;
}

export interface PaginatedMeta {
  count: number;
  nextCursor?: string;
}

// ============================================================================
// /api/v1/journeys
// ============================================================================

export interface JourneyLegInput {
  trainNo: string;
  trainName?: string;
  serviceDate: string;
  fromStationCode: string;
  toStationCode: string;
  scheduledDeparture: string;
  scheduledArrival: string;
  platform?: string;
  coach?: string;
  seat?: string;
  pnr?: string;
}

export interface JourneyLegDto extends JourneyLegSummary {
  status: LegStatus;
  estimatedDeparture?: string;
  estimatedArrival?: string;
  departurePlatform?: string;
  arrivalPlatform?: string;
  delayMinutes?: number;
}

export interface JourneyDto {
  journeyId: string;
  userId: string;
  title?: string;
  status: JourneyStatus;
  originStationCode: string;
  destinationStationCode: string;
  departureTime: string;
  arrivalTime: string;
  passengerCount: number;
  legs: JourneyLegDto[];
  preferences?: JourneyPreferences;
  activePlanBRank?: number;
  bookingRef?: string;
  createdAt: string;
  updatedAt: string;
  completedAt?: string;
}

/** POST /api/v1/journeys */
export interface CreateJourneyRequest {
  userId: string;
  title?: string;
  passengerCount?: number;
  legs: JourneyLegInput[];
  preferences?: JourneyPreferences;
}

export interface CreateJourneyResponse {
  journey: JourneyDto;
}

/** GET /api/v1/journeys */
export interface ListJourneysQuery extends PaginationParams {
  userId?: string;
  status?: JourneyStatus;
}

export interface ListJourneysResponse {
  journeys: JourneyDto[];
  meta: PaginatedMeta;
}

/** GET /api/v1/journeys/{id} */
export interface GetJourneyResponse {
  journey: JourneyDto;
  latestRisk?: JourneyRiskDto | null;
}

/** PATCH /api/v1/journeys/{id} */
export interface UpdateJourneyRequest {
  title?: string;
  status?: JourneyStatus;
  preferences?: JourneyPreferences;
}

export interface UpdateJourneyResponse {
  journey: JourneyDto;
}

// ============================================================================
// /api/v1/journeys/{id}/risk
// ============================================================================

export interface JourneyRiskDto {
  journeyId: string;
  evaluatedAt: string;
  overallRiskLevel: RiskLevel;
  missProbability: number;
  riskScore: number;
  criticalLegIndex?: number;
  nextLegIndex?: number;
  connectionStationCode?: string;
  scheduledBufferMinutes: number;
  projectedBufferMinutes: number;
  requiredTransferMinutes: number;
  inboundDelayMinutes: number;
  fogSeverity?: FogSeverity;
  factors: RiskFactor[];
  recommendation: RiskRecommendation;
}

/** GET /api/v1/journeys/{id}/risk */
export interface GetJourneyRiskResponse {
  risk: JourneyRiskDto;
}

/** POST /api/v1/journeys/{id}/risk */
export interface EvaluateJourneyRiskRequest {
  forceRefresh?: boolean;
  simulatedDelayMinutes?: number;
  simulatedFogSeverity?: FogSeverity;
}

export interface EvaluateJourneyRiskResponse {
  risk: JourneyRiskDto;
  triggeredAlertIds: string[];
}

// ============================================================================
// /api/v1/journeys/{id}/alerts
// ============================================================================

export interface AlertDto {
  journeyId: string;
  alertId: string;
  legIndex?: number;
  type: AlertType;
  severity: AlertSeverity;
  status: AlertStatus;
  escalationLevel: number;
  title: string;
  message: string;
  channels: NotificationChannel[];
  triggeredAt: string;
  acknowledgedAt?: string;
  acknowledgedBy?: string;
  escalatedAt?: string;
  resolvedAt?: string;
  metadata?: Record<string, unknown>;
}

/** GET /api/v1/journeys/{id}/alerts */
export interface ListJourneyAlertsQuery extends PaginationParams {
  status?: AlertStatus;
  severity?: AlertSeverity;
}

export interface ListJourneyAlertsResponse {
  journeyId: string;
  alerts: AlertDto[];
  meta: PaginatedMeta;
}

/** PATCH /api/v1/journeys/{id}/alerts */
export type AlertAction = 'ACKNOWLEDGE' | 'ESCALATE' | 'RESOLVE';

export interface UpdateJourneyAlertRequest {
  alertId: string;
  action: AlertAction;
  actorId: string;
  viaChannel?: NotificationChannel;
  reason?: string;
}

export interface UpdateJourneyAlertResponse {
  alert: AlertDto;
}

// ============================================================================
// /api/v1/journeys/{id}/alternatives
// ============================================================================

export interface PlanBAlternativeDto {
  journeyId: string;
  planId: string;
  rank: number;
  strategy: PlanBStrategy;
  status: PlanBStatus;
  summary: string;
  legs: PlanBLeg[];
  totalDurationMinutes: number;
  arrivalDeltaMinutes: number;
  confidenceScore: number;
  estimatedCost?: {
    amount: number;
    currency: string;
  };
  seatAvailability?: 'AVAILABLE' | 'LIMITED' | 'WAITLIST' | 'UNKNOWN';
  bookingRef?: string;
  generatedAt: string;
  expiresAt?: string;
}

/** GET /api/v1/journeys/{id}/alternatives */
export interface ListJourneyAlternativesResponse {
  journeyId: string;
  alternatives: PlanBAlternativeDto[];
}

/** POST /api/v1/journeys/{id}/alternatives */
export interface GenerateAlternativesRequest {
  criticalLegIndex?: number;
  maxResults?: number;
  strategies?: PlanBStrategy[];
  preferSameStation?: boolean;
}

export interface GenerateAlternativesResponse {
  journeyId: string;
  generatedAt: string;
  alternatives: PlanBAlternativeDto[];
}

/** PATCH /api/v1/journeys/{id}/alternatives */
export interface SelectAlternativeRequest {
  planId: string;
  rank: number;
  confirmBooking?: boolean;
  actorId: string;
}

export interface SelectAlternativeResponse {
  alternative: PlanBAlternativeDto;
  bookingRef?: string;
}

// ============================================================================
// /api/v1/stations/{code}/layout
// ============================================================================

export interface StationLayoutDto {
  stationCode: string;
  stationName: string;
  city?: string;
  platforms: StationPlatform[];
  transferMatrix: PlatformTransferEdge[];
  facilities: StationFacility[];
  defaultTransferMinutes: number;
  layoutVersion: string;
  updatedAt: string;
}

/** GET /api/v1/stations/{code}/layout */
export interface GetStationLayoutQuery {
  fromPlatform?: string;
  toPlatform?: string;
  mobilityAssistance?: boolean;
}

export interface RecommendedTransferRoute {
  fromPlatform: string;
  toPlatform: string;
  estimatedWalkMinutes: number;
  distanceMeters: number;
  stepFree: boolean;
  facilitiesUsed: string[];
}

export interface GetStationLayoutResponse {
  layout: StationLayoutDto;
  recommendedTransfer?: RecommendedTransferRoute;
}

// ============================================================================
// /ws WebSocket Push & Client Messages
// ============================================================================

export type WsPushMessageType =
  | 'SUBSCRIBED'
  | 'RISK_UPDATED'
  | 'ALERT_TRIGGERED'
  | 'ALERT_UPDATED'
  | 'PLATFORM_CHANGED'
  | 'PLAN_B_READY'
  | 'BOOKING_CONFIRMED'
  | 'TELEMETRY_UPDATED'
  | 'JOURNEY_COMPLETED'
  | 'PONG'
  | 'ERROR';

export interface BaseWsPushMessage<
  TType extends WsPushMessageType = WsPushMessageType,
  TPayload = unknown,
> {
  type: TType;
  journeyId: string;
  timestamp: string;
  correlationId?: string;
  payload: TPayload;
}

export type WsSubscribedMessage = BaseWsPushMessage<
  'SUBSCRIBED',
  {
    connId: string;
    journeyStatus: JourneyStatus;
  }
>;

export type WsRiskUpdatedMessage = BaseWsPushMessage<'RISK_UPDATED', JourneyRiskDto>;

export type WsAlertTriggeredMessage = BaseWsPushMessage<'ALERT_TRIGGERED', AlertDto>;

export type WsAlertUpdatedMessage = BaseWsPushMessage<'ALERT_UPDATED', AlertDto>;

export type WsPlatformChangedMessage = BaseWsPushMessage<
  'PLATFORM_CHANGED',
  {
    legIndex: number;
    trainNo: string;
    serviceDate: string;
    stationCode: string;
    previousPlatform?: string;
    newPlatform: string;
    updatedTransferMinutes?: number;
    stepFreeAvailable?: boolean;
  }
>;

export type WsPlanBReadyMessage = BaseWsPushMessage<
  'PLAN_B_READY',
  {
    triggerReason: string;
    alternatives: PlanBAlternativeDto[];
  }
>;

export type WsBookingConfirmedMessage = BaseWsPushMessage<
  'BOOKING_CONFIRMED',
  {
    planId: string;
    rank: number;
    bookingRef: string;
    pnr?: string;
    confirmedAt: string;
  }
>;

export type WsTelemetryUpdatedMessage = BaseWsPushMessage<
  'TELEMETRY_UPDATED',
  {
    trainNo: string;
    serviceDate: string;
    stationCode?: string;
    nextStationCode?: string;
    delayMinutes: number;
    speedKmph?: number;
    fogZone: boolean;
    fogSeverity?: FogSeverity;
    visibilityMeters?: number;
    operationalStatus: TrainOperationalStatus;
    source: TelemetrySource;
  }
>;

export type WsJourneyCompletedMessage = BaseWsPushMessage<
  'JOURNEY_COMPLETED',
  {
    finalStatus: Extract<JourneyStatus, 'COMPLETED' | 'CANCELLED'>;
    completedAt: string;
    totalDelayMinutes: number;
  }
>;

export type WsPongMessage = BaseWsPushMessage<
  'PONG',
  {
    serverTime: string;
  }
>;

export type WsErrorMessage = BaseWsPushMessage<
  'ERROR',
  {
    code: string;
    message: string;
  }
>;

export type WsPushMessage =
  | WsSubscribedMessage
  | WsRiskUpdatedMessage
  | WsAlertTriggeredMessage
  | WsAlertUpdatedMessage
  | WsPlatformChangedMessage
  | WsPlanBReadyMessage
  | WsBookingConfirmedMessage
  | WsTelemetryUpdatedMessage
  | WsJourneyCompletedMessage
  | WsPongMessage
  | WsErrorMessage;

export type WsClientMessage =
  | {
      action: 'SUBSCRIBE';
      journeyId: string;
      shareToken?: string;
    }
  | {
      action: 'PING';
      journeyId: string;
    }
  | {
      action: 'ACK_ALERT';
      journeyId: string;
      alertId: string;
      actorId: string;
    };
