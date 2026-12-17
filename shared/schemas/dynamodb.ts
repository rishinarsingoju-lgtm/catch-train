/**
 * FogMode Single-Table DynamoDB Design
 *
 * Key schema:
 * - Primary index: PK (partition key), SK (sort key)
 * - Global Secondary Index 1: GSI1PK, GSI1SK
 */

export type JourneyStatus =
  | 'PLANNED'
  | 'ACTIVE'
  | 'AT_RISK'
  | 'RECOVERING'
  | 'COMPLETED'
  | 'CANCELLED';

export type LegStatus =
  | 'SCHEDULED'
  | 'RUNNING'
  | 'DELAYED'
  | 'ARRIVED'
  | 'CANCELLED'
  | 'MISSED';

export type RiskLevel = 'LOW' | 'MODERATE' | 'HIGH' | 'CRITICAL';

export type RiskRecommendation =
  | 'PROCEED'
  | 'MONITOR'
  | 'PREPARE_PLAN_B'
  | 'SWITCH_NOW';

export type FogSeverity = 'NONE' | 'LIGHT' | 'MODERATE' | 'DENSE';

export type AlertType =
  | 'CONNECTION_RISK'
  | 'FOG_DELAY'
  | 'PLATFORM_CHANGE'
  | 'MISSED_CONNECTION'
  | 'PLAN_B_READY'
  | 'SYSTEM';

export type AlertSeverity = 'INFO' | 'WARNING' | 'CRITICAL';

export type AlertStatus =
  | 'TRIGGERED'
  | 'ACKNOWLEDGED'
  | 'ESCALATED'
  | 'RESOLVED'
  | 'EXPIRED';

export type NotificationChannel = 'WS' | 'PUSH' | 'SMS' | 'EMAIL' | 'CIRCLE';

export type PlanBStrategy =
  | 'ALTERNATE_TRAIN'
  | 'REROUTE_HUB'
  | 'MULTI_MODAL'
  | 'WAIT_NEXT';

export type PlanBStatus =
  | 'PROPOSED'
  | 'SELECTED'
  | 'BOOKED'
  | 'REJECTED'
  | 'EXPIRED';

export type TrainOperationalStatus =
  | 'ON_TIME'
  | 'DELAYED'
  | 'HELD'
  | 'TERMINATED'
  | 'CANCELLED';

export type TelemetrySource = 'NTES' | 'GPS' | 'SIMULATOR' | 'MANUAL';

export type CongestionLevel = 'CLEAR' | 'MODERATE' | 'HEAVY' | 'BLOCKED';

export type SharePermission =
  | 'VIEW_STATUS'
  | 'VIEW_LOCATION'
  | 'RECEIVE_ALERTS'
  | 'ACKNOWLEDGE_ALERTS';

export type DynamoEntityType =
  | 'JOURNEY'
  | 'LEG_INDEX'
  | 'LATEST_RISK'
  | 'ALERT'
  | 'PLAN_B'
  | 'TRAIN_STATE'
  | 'TELEMETRY_PING'
  | 'SECTION_EVENT'
  | 'STATION_LAYOUT'
  | 'SHARE_LINK'
  | 'WEBSOCKET_CONN'
  | 'EVENT_DEDUPE';

function padTwoDigits(value: number | string): string {
  const raw = typeof value === 'number' ? String(value) : value.trim();
  return raw.padStart(2, '0');
}

/**
 * Partition key (PK) builders for the FogMode single-table design.
 */
export const PK = {
  journey: (jrn: string): `JOURNEY#${string}` => `JOURNEY#${jrn}`,
  train: (trainNo: string, date: string): `TRAIN#${string}#${string}` =>
    `TRAIN#${trainNo}#${date}`,
  section: (sectionId: string): `SECTION#${string}` => `SECTION#${sectionId}`,
  station: (stationCode: string): `STATION#${string}` =>
    `STATION#${stationCode.toUpperCase()}`,
  share: (token: string): `SHARE#${string}` => `SHARE#${token}`,
  event: (eventId: string): `EVENT#${string}` => `EVENT#${eventId}`,
} as const;

/**
 * Sort key (SK) builders for the FogMode single-table design.
 */
export const SK = {
  meta: (): 'META' => 'META',
  leg: (legIndex: number | string): `LEG#${string}` =>
    `LEG#${padTwoDigits(legIndex)}`,
  riskLatest: (): 'RISK#LATEST' => 'RISK#LATEST',
  alert: (alertId: string): `ALERT#${string}` => `ALERT#${alertId}`,
  planB: (rank: number | string): `PLANB#${string}` =>
    `PLANB#${padTwoDigits(rank)}`,
  stateLatest: (): 'STATE#LATEST' => 'STATE#LATEST',
  ping: (isoTs: string): `PING#${string}` => `PING#${isoTs}`,
  congestionLatest: (): 'CONGESTION#LATEST' => 'CONGESTION#LATEST',
  layout: (): 'LAYOUT' => 'LAYOUT',
  conn: (connId: string): `CONN#${string}` => `CONN#${connId}`,
} as const;

/**
 * GSI1 partition key (GSI1PK) builders for secondary access patterns.
 */
export const GSI1PK = {
  user: (userId: string): `USER#${string}` => `USER#${userId}`,
  train: (trainNo: string, date: string): `TRAIN#${string}#${string}` =>
    `TRAIN#${trainNo}#${date}`,
  journey: (jrn: string): `JOURNEY#${string}` => `JOURNEY#${jrn}`,
  conn: (connId: string): `CONN#${string}` => `CONN#${connId}`,
  alertStatus: (status: AlertStatus): `ALERT_STATUS#${AlertStatus}` =>
    `ALERT_STATUS#${status}`,
} as const;

/**
 * GSI1 sort key (GSI1SK) builders for secondary access patterns.
 */
export const GSI1SK = {
  journey: (jrn: string, createdAt?: string): string =>
    createdAt ? `CREATED#${createdAt}#JOURNEY#${jrn}` : `JOURNEY#${jrn}`,
  leg: (jrn: string, legIndex: number | string): `JOURNEY#${string}#LEG#${string}` =>
    `JOURNEY#${jrn}#LEG#${padTwoDigits(legIndex)}`,
  share: (token: string): `SHARE#${string}` => `SHARE#${token}`,
  alert: (triggeredAt: string, alertId: string): `TRIGGERED#${string}#ALERT#${string}` =>
    `TRIGGERED#${triggeredAt}#ALERT#${alertId}`,
} as const;

export interface BaseDynamoItem<
  TPK extends string = string,
  TSK extends string = string,
  TEntity extends DynamoEntityType = DynamoEntityType,
> {
  PK: TPK;
  SK: TSK;
  GSI1PK?: string;
  GSI1SK?: string;
  entityType: TEntity;
  createdAt: string;
  updatedAt: string;
  ttl?: number;
}

export interface JourneyLegSummary {
  legIndex: number;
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

export interface JourneyPreferences {
  maxTransfers?: number;
  preferSameStation?: boolean;
  mobilityAssistance?: boolean;
  autoGeneratePlanB?: boolean;
  notifyChannels?: NotificationChannel[];
}

export interface JourneyItem
  extends BaseDynamoItem<`JOURNEY#${string}`, 'META', 'JOURNEY'> {
  GSI1PK: `USER#${string}`;
  GSI1SK: string;
  journeyId: string;
  userId: string;
  title?: string;
  status: JourneyStatus;
  originStationCode: string;
  destinationStationCode: string;
  departureTime: string;
  arrivalTime: string;
  legCount: number;
  legs: JourneyLegSummary[];
  passengerCount: number;
  preferences?: JourneyPreferences;
  activePlanBRank?: number;
  bookingRef?: string;
  completedAt?: string;
}

export interface LegIndexItem
  extends BaseDynamoItem<`JOURNEY#${string}`, `LEG#${string}`, 'LEG_INDEX'> {
  GSI1PK: `TRAIN#${string}#${string}`;
  GSI1SK: `JOURNEY#${string}#LEG#${string}`;
  journeyId: string;
  legIndex: number;
  trainNo: string;
  trainName?: string;
  serviceDate: string;
  fromStationCode: string;
  toStationCode: string;
  scheduledDeparture: string;
  scheduledArrival: string;
  estimatedDeparture?: string;
  estimatedArrival?: string;
  departurePlatform?: string;
  arrivalPlatform?: string;
  coach?: string;
  seat?: string;
  pnr?: string;
  sectionIds?: string[];
  status: LegStatus;
}

export interface RiskFactor {
  code: string;
  description: string;
  impactMinutes: number;
  weight: number;
}

export interface LatestRiskItem
  extends BaseDynamoItem<`JOURNEY#${string}`, 'RISK#LATEST', 'LATEST_RISK'> {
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
  correlationId?: string;
}

export interface AlertItem
  extends BaseDynamoItem<`JOURNEY#${string}`, `ALERT#${string}`, 'ALERT'> {
  GSI1PK?: `ALERT_STATUS#${AlertStatus}`;
  GSI1SK?: `TRIGGERED#${string}#ALERT#${string}`;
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

export interface PlanBLeg {
  legIndex: number;
  mode: 'RAIL' | 'BUS' | 'CAB' | 'WALK';
  trainNo?: string;
  serviceDate?: string;
  operator?: string;
  fromStationCode: string;
  toStationCode: string;
  departureTime: string;
  arrivalTime: string;
  platform?: string;
  estimatedDelayMinutes?: number;
}

export interface PlanBItem
  extends BaseDynamoItem<`JOURNEY#${string}`, `PLANB#${string}`, 'PLAN_B'> {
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

export interface TrainStateItem
  extends BaseDynamoItem<`TRAIN#${string}#${string}`, 'STATE#LATEST', 'TRAIN_STATE'> {
  trainNo: string;
  serviceDate: string;
  trainName?: string;
  currentStationCode?: string;
  nextStationCode?: string;
  currentSectionId?: string;
  delayMinutes: number;
  speedKmph?: number;
  latitude?: number;
  longitude?: number;
  fogZone: boolean;
  visibilityMeters?: number;
  status: TrainOperationalStatus;
  lastPingAt: string;
  source: TelemetrySource;
}

export interface TelemetryPingItem
  extends BaseDynamoItem<`TRAIN#${string}#${string}`, `PING#${string}`, 'TELEMETRY_PING'> {
  trainNo: string;
  serviceDate: string;
  isoTs: string;
  stationCode?: string;
  sectionId?: string;
  delayMinutes: number;
  speedKmph?: number;
  latitude?: number;
  longitude?: number;
  visibilityMeters?: number;
  fogSeverity?: FogSeverity;
  platform?: string;
  source: TelemetrySource;
  rawPayload?: Record<string, unknown>;
}

export interface SectionEventItem
  extends BaseDynamoItem<`SECTION#${string}`, 'CONGESTION#LATEST', 'SECTION_EVENT'> {
  sectionId: string;
  sectionName?: string;
  fromStationCode: string;
  toStationCode: string;
  congestionLevel: CongestionLevel;
  fogSeverity: FogSeverity;
  visibilityMeters?: number;
  averageDelayMinutes: number;
  affectedTrainNos: string[];
  reportedAt: string;
  estimatedClearAt?: string;
  cause?: string;
}

export interface StationPlatform {
  platformNumber: string;
  trackType?: 'MAIN' | 'LOOP' | 'TERMINAL';
  accessible: boolean;
  amenities: string[];
  coordinates?: {
    x: number;
    y: number;
  };
}

export interface PlatformTransferEdge {
  fromPlatform: string;
  toPlatform: string;
  walkMinutes: number;
  distanceMeters: number;
  hasEscalator: boolean;
  hasLift: boolean;
  stepFree: boolean;
}

export interface StationFacility {
  id: string;
  type:
    | 'FOOT_OVER_BRIDGE'
    | 'SUBWAY'
    | 'ESCALATOR'
    | 'ELEVATOR'
    | 'EXIT'
    | 'WAITING_ROOM'
    | 'HELP_DESK';
  label: string;
  platformsServed: string[];
  coordinates?: {
    x: number;
    y: number;
  };
}

export interface StationLayoutItem
  extends BaseDynamoItem<`STATION#${string}`, 'LAYOUT', 'STATION_LAYOUT'> {
  stationCode: string;
  stationName: string;
  city?: string;
  platforms: StationPlatform[];
  transferMatrix: PlatformTransferEdge[];
  facilities: StationFacility[];
  defaultTransferMinutes: number;
  layoutVersion: string;
}

export interface ShareLinkItem
  extends BaseDynamoItem<`SHARE#${string}`, 'META', 'SHARE_LINK'> {
  GSI1PK: `JOURNEY#${string}`;
  GSI1SK: `SHARE#${string}`;
  token: string;
  journeyId: string;
  createdBy: string;
  recipientLabel?: string;
  permissions: SharePermission[];
  active: boolean;
  expiresAt: string;
  revokedAt?: string;
  lastAccessedAt?: string;
}

export interface WebSocketConnItem
  extends BaseDynamoItem<`JOURNEY#${string}`, `CONN#${string}`, 'WEBSOCKET_CONN'> {
  GSI1PK: `CONN#${string}`;
  GSI1SK: `JOURNEY#${string}`;
  journeyId: string;
  connId: string;
  userId?: string;
  shareToken?: string;
  connectedAt: string;
  lastHeartbeatAt?: string;
  userAgent?: string;
}

export interface EventDedupeItem
  extends BaseDynamoItem<`EVENT#${string}`, 'META', 'EVENT_DEDUPE'> {
  eventId: string;
  detailType: string;
  consumer: string;
  processedAt: string;
  correlationId?: string;
}

export type FogModeDynamoItem =
  | JourneyItem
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
  | EventDedupeItem;
