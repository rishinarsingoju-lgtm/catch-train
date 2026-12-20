export type RiskLevel =
  | 'ON_TRACK'
  | 'CAUTION'
  | 'HIGH_RISK'
  | 'CRITICAL'
  | 'MISSED';

export type FreshnessTier =
  | 'FRESH'
  | 'SLIGHTLY_STALE'
  | 'ESTIMATED'
  | 'BLACKOUT';

export type JourneyStatus =
  | 'DRAFT'
  | 'ACTIVE'
  | 'AT_RISK'
  | 'RECOVERING'
  | 'COMPLETED'
  | 'CANCELLED';

export type AlertState =
  | 'OPEN'
  | 'SEEN'
  | 'ACKED'
  | 'ACTED'
  | 'ESCALATED'
  | 'EXPIRED';

export type PlanBStatus = 'SUGGESTED' | 'CONSIDERING' | 'BOOKED';

export interface JourneyLeg {
  legIndex: number;
  trainNo: string;
  trainName?: string;
  serviceDate: string;
  fromStationCode: string;
  toStationCode: string;
  scheduledDeparture?: string;
  scheduledArrival?: string;
  platform?: string;
}

export interface Journey {
  journeyId: string;
  userId: string;
  title?: string;
  status: JourneyStatus;
  originStationCode: string;
  destinationStationCode: string;
  departureTime: string;
  arrivalTime: string;
  passengerCount: number;
  legs: JourneyLeg[];
  activePlanBRank?: number;
  bookingRef?: string;
  createdAt: string;
  updatedAt: string;
}

export interface RiskFactor {
  code: string;
  description: string;
  impactMinutes: number;
  weight: number;
}

export interface JourneyRisk {
  journeyId: string;
  evaluatedAt: string;
  overallRiskLevel: RiskLevel;
  survivalProbability: number;
  survivalPercentage: number;
  missProbability: number;
  riskScore: number;
  criticalLegIndex?: number;
  nextLegIndex?: number;
  connectionStationCode?: string;
  scheduledBufferMinutes: number;
  projectedBufferMinutes: number;
  requiredTransferMinutes: number;
  inboundDelayMinutes: number;
  fogSeverity?: string;
  freshnessTier?: FreshnessTier;
  showAsLive?: boolean;
  telemetrySource?: string;
  hasLiveTelemetry?: boolean;
  transferWalkSource?: string;
  isSimulated?: boolean;
  correlationId?: string;
  projectedArrivalA1?: string;
  projectedDepartureD2?: string;
  factors?: RiskFactor[];
  recommendation: string;
}

export interface AlertItem {
  journeyId: string;
  alertId: string;
  type: string;
  severity: 'INFO' | 'WARNING' | 'CRITICAL';
  state?: AlertState;
  status: AlertState;
  escalationLevel: number;
  title: string;
  message: string;
  triggeredAt: string;
  acknowledgedAt?: string;
  escalatedAt?: string;
  expiredAt?: string;
  riskLevel?: RiskLevel;
  survivalPercentage?: number;
}

export interface PlanBAlternative {
  journeyId: string;
  planId: string;
  rank: number;
  strategy: string;
  status: PlanBStatus;
  summary: string;
  mode: string;
  fromStationCode: string;
  toStationCode: string;
  departureTime: string;
  arrivalTime: string;
  originalTrainNo?: string;
  backupTrainNo?: string;
  serviceDate: string;
  platform?: string;
  transferBufferMinutes: number;
  totalDurationMinutes: number;
  arrivalDeltaMinutes: number;
  confidenceScore: number;
  seatAvailability?: string;
  estimatedCost?: { amount: number; currency: string };
  irctcRedirectUrl: string;
  tracksBothTrains?: boolean;
  bookingRef?: string;
}

export interface StationPlatform {
  platformNumber: string;
  accessible: boolean;
  amenities: string[];
}

export interface TransferRoute {
  stationCode: string;
  fromNode: string;
  toNode: string;
  pathNodes: string[];
  distanceMeters: number;
  estimatedWalkSeconds: number;
  estimatedWalkMinutes: number;
  paceMps: number;
  stepFree: boolean;
  facilitiesUsed: string[];
  instructions: string[];
}

export interface StationNode {
  nodeId: string;
  kind: string;
  label: string;
  platformNumber?: string;
  accessible: boolean;
  coordinates?: { x: number; y: number };
}

export interface StationEdge {
  fromNode: string;
  toNode: string;
  distanceMeters: number;
  stepFree: boolean;
  instruction: string;
  hasLift?: boolean;
  hasEscalator?: boolean;
}

export interface StationLayoutResponse {
  layout: {
    stationCode: string;
    stationName: string;
    city: string;
    defaultTransferMinutes: number;
    platforms: StationPlatform[];
    nodes?: StationNode[];
    edges?: StationEdge[];
  };
  source: string;
  recommendedTransfer?: TransferRoute;
}

export interface ShareResponse {
  token: string;
  shareUrl: string;
  journeyId: string;
  label?: string;
  permissions: string[];
  createdAt: string;
  expiresAt: string;
}

export interface SharedPublicView {
  journeyId: string;
  title: string;
  status: JourneyStatus;
  originStationCode: string;
  destinationStationCode: string;
  departureTime: string;
  arrivalTime: string;
  legs: JourneyLeg[];
  latestRisk: JourneyRisk | null;
  share: {
    label?: string;
    permissions: string[];
    expiresAt: string;
  };
}

export interface OfflineSnapshot {
  cachedAt: string;
  journey: Journey;
  risk: JourneyRisk | null;
  alternatives: PlanBAlternative[];
}

export interface UserPreferences {
  language: 'en' | 'hi';
  batterySaver: boolean;
  gpsConsent: boolean;
  notificationsEnabled: boolean;
}

export interface CreateJourneyPayload {
  title?: string;
  passengerCount?: number;
  legs: JourneyLeg[];
  preferences?: Partial<UserPreferences>;
}

export type SimulatorScenario =
  | 'NORMAL'
  | 'DENSE_FOG'
  | 'CONGESTION'
  | 'UNSCHEDULED_HALT'
  | 'API_BLACKOUT'
  | 'RECOVERY';
