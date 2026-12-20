import type {
  AlertItem,
  CreateJourneyPayload,
  Journey,
  JourneyRisk,
  OfflineSnapshot,
  PlanBAlternative,
  SharedPublicView,
  ShareResponse,
  SimulatorScenario,
  StationLayoutResponse,
  UserPreferences,
} from './types';

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'
).replace(/\/$/, '');

const SESSION_STORAGE_KEY = 'catch-train.sessionId';
const OFFLINE_CACHE_KEY = 'catch-train.offlineSnapshot';

export function getSessionId(): string {
  const existing = window.localStorage.getItem(SESSION_STORAGE_KEY);
  if (existing) return existing;

  const generated =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `sess-${Math.random().toString(36).slice(2)}-${Date.now()}`;
  window.localStorage.setItem(SESSION_STORAGE_KEY, generated);
  return generated;
}

export function saveOfflineSnapshot(snapshot: OfflineSnapshot): void {
  try {
    window.localStorage.setItem(OFFLINE_CACHE_KEY, JSON.stringify(snapshot));
  } catch {
    // ignore storage quota errors
  }
}

export function loadOfflineSnapshot(): OfflineSnapshot | null {
  try {
    const raw = window.localStorage.getItem(OFFLINE_CACHE_KEY);
    if (!raw) return null;
    return JSON.parse(raw) as OfflineSnapshot;
  } catch {
    return null;
  }
}

function sanitizeApiError(rawMsg: unknown, status: number): string {
  const msg = typeof rawMsg === 'string' ? rawMsg.trim() : '';
  if (!msg) {
    if (status === 401 || status === 403) return 'Session expired. Please reload and try again.';
    if (status === 404) return 'Requested journey or train could not be found.';
    return 'Unable to complete this request right now. Please try again.';
  }
  // Never show raw embedded JSON or "Railway API HTTP xxx:" prefixes to passengers
  const jsonStart = msg.indexOf('{');
  if (jsonStart !== -1) {
    try {
      const parsed = JSON.parse(msg.slice(jsonStart)) as {
        error?: { message?: string };
        message?: string;
      };
      const inner = parsed?.error?.message || parsed?.message;
      if (inner && typeof inner === 'string') return inner.trim();
    } catch {
      const prefix = msg.slice(0, jsonStart).replace(/[:\-\s]+$/, '').trim();
      if (prefix && !prefix.startsWith('Railway API HTTP')) return prefix;
      return 'Could not verify train schedule for the selected route and date.';
    }
  }
  return msg.replace(/^Railway API HTTP \d+\s*\([^)]*\):\s*/i, '').trim();
}

async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const sessionId = getSessionId();
  const headers = new Headers(init.headers);
  headers.set('X-Session-Id', sessionId);
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers,
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const rawMessage = data && data.error && data.error.message;
    throw new Error(sanitizeApiError(rawMessage, res.status));
  }
  return data as T;
}

export async function createJourney(
  payload: CreateJourneyPayload
): Promise<Journey> {
  const res = await apiFetch<{ journey: Journey }>('/api/v1/journeys', {
    method: 'POST',
    body: JSON.stringify({
      title: payload.title,
      passengerCount: payload.passengerCount ?? 1,
      legs: payload.legs,
      preferences: payload.preferences,
    }),
  });
  return res.journey;
}

export async function listJourneys(): Promise<Journey[]> {
  const res = await apiFetch<{ journeys: Journey[] }>('/api/v1/journeys');
  return res.journeys;
}

export async function getJourney(
  journeyId: string
): Promise<{ journey: Journey; latestRisk: JourneyRisk | null }> {
  return apiFetch<{ journey: Journey; latestRisk: JourneyRisk | null }>(
    `/api/v1/journeys/${encodeURIComponent(journeyId)}`
  );
}

export async function listJourneyAlerts(
  journeyId: string
): Promise<AlertItem[]> {
  const res = await apiFetch<{ alerts: AlertItem[] }>(
    `/api/v1/journeys/${encodeURIComponent(journeyId)}/alerts`
  );
  return res.alerts;
}

export async function acknowledgeAlert(
  journeyId: string,
  alertId: string
): Promise<AlertItem> {
  const res = await apiFetch<{ alert: AlertItem }>(
    `/api/v1/journeys/${encodeURIComponent(journeyId)}/alerts/${encodeURIComponent(alertId)}/ack`,
    {
      method: 'POST',
      body: JSON.stringify({ viaChannel: 'WS' }),
    }
  );
  return res.alert;
}

export async function getAlternatives(
  journeyId: string
): Promise<PlanBAlternative[]> {
  const res = await apiFetch<{ alternatives: PlanBAlternative[] }>(
    `/api/v1/journeys/${encodeURIComponent(journeyId)}/alternatives`
  );
  return res.alternatives;
}

export async function selectAlternative(
  journeyId: string,
  planId: string
): Promise<{ alternative: PlanBAlternative; redirectUrl: string }> {
  return apiFetch<{ alternative: PlanBAlternative; redirectUrl: string }>(
    `/api/v1/journeys/${encodeURIComponent(journeyId)}/alternatives/select`,
    {
      method: 'POST',
      body: JSON.stringify({ planId }),
    }
  );
}

export async function confirmAlternative(
  journeyId: string,
  planId: string
): Promise<{ alternative: PlanBAlternative; bookingRef: string }> {
  return apiFetch<{ alternative: PlanBAlternative; bookingRef: string }>(
    `/api/v1/journeys/${encodeURIComponent(journeyId)}/alternatives/${encodeURIComponent(planId)}/confirm`,
    {
      method: 'POST',
      body: JSON.stringify({}),
    }
  );
}

export async function getStationLayout(
  stationCode: string,
  fromNode?: string,
  toNode?: string,
  stepFree = false
): Promise<StationLayoutResponse> {
  const params = new URLSearchParams();
  if (fromNode && toNode) {
    params.set('from', fromNode);
    params.set('to', toNode);
    params.set('stepFree', String(stepFree));
  }
  const qs = params.toString();
  return apiFetch<StationLayoutResponse>(
    `/api/v1/stations/${encodeURIComponent(stationCode)}/layout${qs ? `?${qs}` : ''}`
  );
}

export async function createShareLink(
  journeyId: string,
  label = 'Family Circle'
): Promise<ShareResponse> {
  return apiFetch<ShareResponse>(
    `/api/v1/journeys/${encodeURIComponent(journeyId)}/share`,
    {
      method: 'POST',
      body: JSON.stringify({ label, expiryHours: 48 }),
    }
  );
}

export async function getSharedJourney(
  token: string
): Promise<SharedPublicView> {
  return apiFetch<SharedPublicView>(
    `/api/v1/shared/${encodeURIComponent(token)}`
  );
}

export async function updateUserPreferences(
  preferences: Partial<UserPreferences>
): Promise<UserPreferences> {
  const res = await apiFetch<{ preferences: UserPreferences }>(
    '/api/v1/users/me/preferences',
    {
      method: 'PATCH',
      body: JSON.stringify(preferences),
    }
  );
  return res.preferences;
}

export async function runSimulator(params: {
  scenario: SimulatorScenario;
  journeyId: string;
  trainNo?: string;
  serviceDate?: string;
  steps?: number;
}): Promise<{ scenario: string }> {
  return apiFetch<{ scenario: string }>('/api/v1/simulator/run', {
    method: 'POST',
    body: JSON.stringify({
      scenario: params.scenario,
      journeyId: params.journeyId,
      trainNo: params.trainNo,
      serviceDate: params.serviceDate,
      steps: params.steps ?? 8,
      dispatch: true,
    }),
  });
}
