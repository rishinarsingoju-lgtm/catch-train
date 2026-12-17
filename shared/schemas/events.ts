import type {
  AlertSeverity,
  AlertType,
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
  SharePermission,
  TelemetrySource,
  TrainOperationalStatus,
} from './dynamodb';

export const EVENT_SCHEMA_VERSION = '1.0' as const;

export type FogModeDetailType =
  | 'JourneyCreated'
  | 'JourneyCompleted'
  | 'TelemetryIngested'
  | 'ConnectionRiskEvaluated'
  | 'AlertTriggered'
  | 'AlertAcknowledged'
  | 'AlertEscalated'
  | 'PlatformChanged'
  | 'PlanBGenerated'
  | 'BookingConfirmed'
  | 'JourneyShared';

/**
 * Standard EventBridge envelope used across all FogMode domain events.
 */
export interface EventBridgeEnvelope<
  TDetailType extends FogModeDetailType = FogModeDetailType,
  TDetail = unknown,
  TJourneyId extends string | null = string,
> {
  version: string;
  eventId: string;
  occurredAt: string;
  correlationId: string;
  journeyId: TJourneyId;
  detailType: TDetailType;
  detail: TDetail;
}

export interface JourneyCreatedDetail {
  journeyId: string;
  userId: string;
  title?: string;
  status: JourneyStatus;
  originStationCode: string;
  destinationStationCode: string;
  departureTime: string;
  arrivalTime: string;
  passengerCount: number;
  legs: JourneyLegSummary[];
  preferences?: JourneyPreferences;
}

export interface JourneyCompletedDetail {
  journeyId: string;
  userId: string;
  completedAt: string;
  finalStatus: Extract<JourneyStatus, 'COMPLETED' | 'CANCELLED'>;
  actualArrivalTime?: string;
  totalDelayMinutes: number;
  usedPlanBRank?: number;
  legsCompleted: number;
}

export interface TelemetryIngestedDetail {
  trainNo: string;
  serviceDate: string;
  isoTs: string;
  stationCode?: string;
  nextStationCode?: string;
  sectionId?: string;
  delayMinutes: number;
  previousDelayMinutes?: number;
  speedKmph?: number;
  latitude?: number;
  longitude?: number;
  fogZone: boolean;
  fogSeverity?: FogSeverity;
  visibilityMeters?: number;
  platform?: string;
  operationalStatus: TrainOperationalStatus;
  source: TelemetrySource;
  affectedJourneyIds?: string[];
}

export interface ConnectionRiskEvaluatedDetail {
  journeyId: string;
  evaluatedAt: string;
  previousRiskLevel?: RiskLevel;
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

export interface AlertTriggeredDetail {
  journeyId: string;
  alertId: string;
  legIndex?: number;
  type: AlertType;
  severity: AlertSeverity;
  title: string;
  message: string;
  channels: NotificationChannel[];
  triggeredAt: string;
  escalationLevel: number;
  metadata?: Record<string, unknown>;
}

export interface AlertAcknowledgedDetail {
  journeyId: string;
  alertId: string;
  acknowledgedAt: string;
  acknowledgedBy: string;
  viaChannel?: NotificationChannel;
  note?: string;
}

export interface AlertEscalatedDetail {
  journeyId: string;
  alertId: string;
  previousEscalationLevel: number;
  newEscalationLevel: number;
  escalatedAt: string;
  reason: string;
  targetChannels: NotificationChannel[];
  notifiedRecipients?: string[];
}

export interface PlatformChangedDetail {
  journeyId: string;
  legIndex: number;
  trainNo: string;
  serviceDate: string;
  stationCode: string;
  previousPlatform?: string;
  newPlatform: string;
  detectedAt: string;
  updatedTransferMinutes?: number;
  stepFreeAvailable?: boolean;
  source: TelemetrySource;
}

export interface PlanBOptionSummary {
  planId: string;
  rank: number;
  strategy: PlanBStrategy;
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
}

export interface PlanBGeneratedDetail {
  journeyId: string;
  generatedAt: string;
  triggerReason: string;
  criticalLegIndex?: number;
  options: PlanBOptionSummary[];
  expiresAt?: string;
}

export interface BookingConfirmedDetail {
  journeyId: string;
  planId: string;
  rank: number;
  bookingRef: string;
  pnr?: string;
  confirmedAt: string;
  confirmedBy: string;
  totalCharged?: {
    amount: number;
    currency: string;
  };
  legs: PlanBLeg[];
}

export interface JourneySharedDetail {
  journeyId: string;
  token: string;
  createdBy: string;
  recipientLabel?: string;
  permissions: SharePermission[];
  shareUrl?: string;
  expiresAt: string;
  sharedAt: string;
}

export type JourneyCreatedEvent = EventBridgeEnvelope<
  'JourneyCreated',
  JourneyCreatedDetail
>;
export type JourneyCompletedEvent = EventBridgeEnvelope<
  'JourneyCompleted',
  JourneyCompletedDetail
>;
export type TelemetryIngestedEvent = EventBridgeEnvelope<
  'TelemetryIngested',
  TelemetryIngestedDetail,
  string | null
>;
export type ConnectionRiskEvaluatedEvent = EventBridgeEnvelope<
  'ConnectionRiskEvaluated',
  ConnectionRiskEvaluatedDetail
>;
export type AlertTriggeredEvent = EventBridgeEnvelope<
  'AlertTriggered',
  AlertTriggeredDetail
>;
export type AlertAcknowledgedEvent = EventBridgeEnvelope<
  'AlertAcknowledged',
  AlertAcknowledgedDetail
>;
export type AlertEscalatedEvent = EventBridgeEnvelope<
  'AlertEscalated',
  AlertEscalatedDetail
>;
export type PlatformChangedEvent = EventBridgeEnvelope<
  'PlatformChanged',
  PlatformChangedDetail
>;
export type PlanBGeneratedEvent = EventBridgeEnvelope<
  'PlanBGenerated',
  PlanBGeneratedDetail
>;
export type BookingConfirmedEvent = EventBridgeEnvelope<
  'BookingConfirmed',
  BookingConfirmedDetail
>;
export type JourneySharedEvent = EventBridgeEnvelope<
  'JourneyShared',
  JourneySharedDetail
>;

export type FogModeEvent =
  | JourneyCreatedEvent
  | JourneyCompletedEvent
  | TelemetryIngestedEvent
  | ConnectionRiskEvaluatedEvent
  | AlertTriggeredEvent
  | AlertAcknowledgedEvent
  | AlertEscalatedEvent
  | PlatformChangedEvent
  | PlanBGeneratedEvent
  | BookingConfirmedEvent
  | JourneySharedEvent;

export interface FogModeEventDetailMap {
  JourneyCreated: JourneyCreatedDetail;
  JourneyCompleted: JourneyCompletedDetail;
  TelemetryIngested: TelemetryIngestedDetail;
  ConnectionRiskEvaluated: ConnectionRiskEvaluatedDetail;
  AlertTriggered: AlertTriggeredDetail;
  AlertAcknowledged: AlertAcknowledgedDetail;
  AlertEscalated: AlertEscalatedDetail;
  PlatformChanged: PlatformChangedDetail;
  PlanBGenerated: PlanBGeneratedDetail;
  BookingConfirmed: BookingConfirmedDetail;
  JourneyShared: JourneySharedDetail;
}

export function createEventEnvelope<TDetailType extends FogModeDetailType>(params: {
  eventId: string;
  occurredAt: string;
  correlationId: string;
  journeyId: TDetailType extends 'TelemetryIngested' ? string | null : string;
  detailType: TDetailType;
  detail: FogModeEventDetailMap[TDetailType];
  version?: string;
}): EventBridgeEnvelope<
  TDetailType,
  FogModeEventDetailMap[TDetailType],
  TDetailType extends 'TelemetryIngested' ? string | null : string
> {
  return {
    version: params.version ?? EVENT_SCHEMA_VERSION,
    eventId: params.eventId,
    occurredAt: params.occurredAt,
    correlationId: params.correlationId,
    journeyId: params.journeyId,
    detailType: params.detailType,
    detail: params.detail,
  };
}
