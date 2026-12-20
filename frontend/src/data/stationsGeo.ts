import type { Journey, JourneyRisk } from '../types';

export interface StationGeo {
  code: string;
  name: string;
  city: string;
  lat: number;
  lng: number;
}

export const STATIONS_GEO: Record<string, StationGeo> = {
  INDB: { code: 'INDB', name: 'Indore Jn BG', city: 'Indore', lat: 22.7177, lng: 75.8682 },
  BPL: { code: 'BPL', name: 'Bhopal Jn', city: 'Bhopal', lat: 23.2689, lng: 77.4136 },
  MAS: { code: 'MAS', name: 'MGR Chennai Central', city: 'Chennai', lat: 13.0827, lng: 80.2757 },
  BZA: { code: 'BZA', name: 'Vijayawada Jn', city: 'Vijayawada', lat: 16.5187, lng: 80.6199 },
  VSKP: { code: 'VSKP', name: 'Visakhapatnam Jn', city: 'Visakhapatnam', lat: 17.7216, lng: 83.2896 },
  HYB: { code: 'HYB', name: 'Hyderabad Deccan', city: 'Hyderabad', lat: 17.3924, lng: 78.4682 },
  SC: { code: 'SC', name: 'Secunderabad Jn', city: 'Secunderabad', lat: 17.4344, lng: 78.5013 },
  MMCT: { code: 'MMCT', name: 'Mumbai Central', city: 'Mumbai', lat: 18.9696, lng: 72.8194 },
  KOTA: { code: 'KOTA', name: 'Kota Jn', city: 'Kota', lat: 25.2233, lng: 75.8777 },
  NDLS: { code: 'NDLS', name: 'New Delhi', city: 'New Delhi', lat: 28.6428, lng: 77.2194 },
  BBS: { code: 'BBS', name: 'Bhubaneswar', city: 'Bhubaneswar', lat: 20.2669, lng: 85.8436 },
  HWH: { code: 'HWH', name: 'Howrah Jn', city: 'Kolkata', lat: 22.5839, lng: 88.3426 },
  NGP: { code: 'NGP', name: 'Nagpur Jn', city: 'Nagpur', lat: 21.1506, lng: 79.0888 },
  PUNE: { code: 'PUNE', name: 'Pune Jn', city: 'Pune', lat: 18.5289, lng: 73.8745 },
  SBC: { code: 'SBC', name: 'KSR Bengaluru', city: 'Bengaluru', lat: 12.9781, lng: 77.5697 },
  CNB: { code: 'CNB', name: 'Kanpur Central', city: 'Kanpur', lat: 26.4534, lng: 80.3511 },
  LKO: { code: 'LKO', name: 'Lucknow Charbagh NR', city: 'Lucknow', lat: 26.8317, lng: 80.9191 },
  PNBE: { code: 'PNBE', name: 'Patna Jn', city: 'Patna', lat: 25.6031, lng: 85.1376 },
  ADI: { code: 'ADI', name: 'Ahmedabad Jn', city: 'Ahmedabad', lat: 23.0268, lng: 72.6009 },
  ST: { code: 'ST', name: 'Surat', city: 'Surat', lat: 21.2049, lng: 72.8411 },
  BRC: { code: 'BRC', name: 'Vadodara Jn', city: 'Vadodara', lat: 22.3106, lng: 73.1812 },
  JBP: { code: 'JBP', name: 'Jabalpur Jn', city: 'Jabalpur', lat: 23.1656, lng: 79.9511 },
  GWL: { code: 'GWL', name: 'Gwalior Jn', city: 'Gwalior', lat: 26.2156, lng: 78.1817 },
  AGC: { code: 'AGC', name: 'Agra Cantt', city: 'Agra', lat: 27.1586, lng: 77.9892 },
  RJPB: { code: 'RJPB', name: 'Rajendra Nagar T', city: 'Patna', lat: 25.6006, lng: 85.1611 },
  MDU: { code: 'MDU', name: 'Madurai Jn', city: 'Madurai', lat: 9.9197, lng: 78.1112 },
  CBE: { code: 'CBE', name: 'Coimbatore Jn', city: 'Coimbatore', lat: 10.9974, lng: 76.9669 },
  ERS: { code: 'ERS', name: 'Ernakulam Jn', city: 'Kochi', lat: 9.9693, lng: 76.2904 },
  TVC: { code: 'TVC', name: 'Thiruvananthapuram Ctl', city: 'Thiruvananthapuram', lat: 8.4882, lng: 76.9525 },
  GHY: { code: 'GHY', name: 'Guwahati', city: 'Guwahati', lat: 26.1823, lng: 91.7511 },
  JP: { code: 'JP', name: 'Jaipur Jn', city: 'Jaipur', lat: 26.9197, lng: 75.7878 },
  UDR: { code: 'UDR', name: 'Udaipur City', city: 'Udaipur', lat: 24.5687, lng: 73.7003 },
};

function hashCode(value: string): number {
  let hash = 2166136261;
  for (let i = 0; i < value.length; i += 1) {
    hash ^= value.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

export function getStationGeo(rawCode: string): StationGeo {
  const code = rawCode.trim().toUpperCase();
  if (STATIONS_GEO[code]) {
    return STATIONS_GEO[code];
  }
  // Deterministic coordinate placement within central Indian rail grid if custom code
  const h = hashCode(code || 'RAIL');
  const lat = 14.5 + ((h % 1300) / 100);
  const lng = 74.0 + (((h >>> 8) % 1200) / 100);
  return {
    code: code || 'STN',
    name: `${code || 'Station'} Jn`,
    city: code || 'Junction',
    lat: Number(lat.toFixed(4)),
    lng: Number(lng.toFixed(4)),
  };
}

export function haversineKm(fromCode: string, toCode: string): number {
  const a = getStationGeo(fromCode);
  const b = getStationGeo(toCode);
  if (a.code === b.code) return 0;
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const R = 6371;
  const dLat = toRad(b.lat - a.lat);
  const dLng = toRad(b.lng - a.lng);
  const sinLat = Math.sin(dLat / 2);
  const sinLng = Math.sin(dLng / 2);
  const h =
    sinLat * sinLat +
    Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * sinLng * sinLng;
  return Math.round(2 * R * Math.asin(Math.min(1, Math.sqrt(h))));
}

function addMinutesUtc(baseIso: string, minutes: number): string {
  const ms = Date.parse(baseIso);
  if (Number.isNaN(ms)) return baseIso;
  return new Date(ms + Math.round(minutes) * 60_000).toISOString().replace('.000Z', 'Z');
}

export function formatUtcHhMm(iso: string | undefined): string {
  if (!iso || iso.length < 16) return '--:--';
  return iso.slice(11, 16);
}

const HUB_DEFAULT_WALK_MINUTES: Record<string, number> = {
  BZA: 8,
  SC: 9,
  BPL: 7,
  HYB: 7,
  KOTA: 6,
  NDLS: 13,
  VSKP: 8,
  MAS: 11,
};

export interface ComputedScheduleEstimate {
  leg1DistanceKm: number;
  leg2DistanceKm: number;
  leg1DepartureIso: string;
  leg1ArrivalIso: string;
  leg2DepartureIso: string | null;
  leg2ArrivalIso: string | null;
  expectedArrivalHhMm: string;
  cutoffHhMm: string;
  walkMinutes: number;
  scheduledBufferMinutes: number;
  fogAvgMinutes: number;
  netBufferMinutes: number;
  survivalPct: number;
  badge: 'ON TRACK' | 'CAUTION' | 'HIGH RISK';
  badgeVariant: 'success' | 'warning' | 'error';
  rationale: string;
}

export function computeTrainSchedule(params: {
  mode: 'single' | 'connecting';
  fromCode: string;
  toCode: string;
  hubCode?: string;
  train1No: string;
  train2No?: string;
  serviceDate: string;
}): ComputedScheduleEstimate {
  const { mode, fromCode, toCode, hubCode = '', train1No, train2No = '', serviceDate } = params;
  const target1 = mode === 'connecting' && hubCode ? hubCode : toCode;
  const leg1DistanceKm = Math.max(45, haversineKm(fromCode, target1));
  const leg2DistanceKm =
    mode === 'connecting' && hubCode ? Math.max(35, haversineKm(hubCode, toCode)) : 0;

  const h1 = hashCode(`${train1No}-${fromCode}-${target1}`);
  const h2 = hashCode(`${train2No}-${hubCode}-${toCode}`);

  // Distinct deterministic departure slot between 01:10 UTC and 17:55 UTC (06:40 - 23:25 IST)
  const depHour = 1 + (h1 % 16);
  const depMinute = ((h1 >>> 5) % 12) * 5;
  const baseStartIso = `${serviceDate}T${String(depHour).padStart(2, '0')}:${String(depMinute).padStart(2, '0')}:00Z`;

  // Realistic Indian Railways express average speed 55-73 km/h + halt padding
  const speed1Kmph = 55 + (h1 % 19);
  const leg1DurationMin = Math.max(50, Math.round((leg1DistanceKm / speed1Kmph) * 60 + 10));
  const leg1ArrivalIso = addMinutesUtc(baseStartIso, leg1DurationMin);

  // Latitude-aware winter fog exposure: northern corridors (>=23N) have higher winter fog drift
  const midLat = (getStationGeo(fromCode).lat + getStationGeo(target1).lat) / 2;
  const fogBase = midLat >= 25 ? 14 : midLat >= 22 ? 10 : 5;
  const fogAvgMinutes = fogBase + (h1 % 9);

  if (mode === 'single') {
    const expectedArrIso = addMinutesUtc(leg1ArrivalIso, fogAvgMinutes);
    const survivalPct = Math.max(88, Math.min(97, 97 - Math.round(fogAvgMinutes / 3)));
    return {
      leg1DistanceKm,
      leg2DistanceKm: 0,
      leg1DepartureIso: baseStartIso,
      leg1ArrivalIso,
      leg2DepartureIso: null,
      leg2ArrivalIso: null,
      expectedArrivalHhMm: formatUtcHhMm(expectedArrIso),
      cutoffHhMm: 'DIRECT',
      walkMinutes: 0,
      scheduledBufferMinutes: leg1DurationMin,
      fogAvgMinutes,
      netBufferMinutes: 0,
      survivalPct,
      badge: 'ON TRACK',
      badgeVariant: 'success',
      rationale: `Train ${train1No} covers ${leg1DistanceKm} km direct from ${fromCode} to ${toCode} (~${Math.floor(leg1DurationMin / 60)}h ${leg1DurationMin % 60}m) with no interchange transfer risk.`,
    };
  }

  const walkMinutes = HUB_DEFAULT_WALK_MINUTES[hubCode] ?? 7 + (h2 % 5);
  // Scheduled interchange gap: 28 to 68 min based on train pair
  const scheduledBufferMinutes = 28 + ((h1 ^ h2) % 41);
  const leg2DepartureIso = addMinutesUtc(leg1ArrivalIso, scheduledBufferMinutes);

  const speed2Kmph = 56 + (h2 % 18);
  const leg2DurationMin = Math.max(45, Math.round((leg2DistanceKm / speed2Kmph) * 60 + 8));
  const leg2ArrivalIso = addMinutesUtc(leg2DepartureIso, leg2DurationMin);

  const expectedArrIso = addMinutesUtc(leg1ArrivalIso, fogAvgMinutes);
  const netBufferMinutes = scheduledBufferMinutes - walkMinutes - fogAvgMinutes;

  let survivalPct = 92;
  if (netBufferMinutes < 0) {
    survivalPct = Math.max(24, 52 + netBufferMinutes * 2);
  } else if (netBufferMinutes < 10) {
    survivalPct = 62 + netBufferMinutes * 2;
  } else {
    survivalPct = Math.min(96, 82 + Math.round(netBufferMinutes * 0.45));
  }

  const badge: ComputedScheduleEstimate['badge'] =
    survivalPct >= 85 ? 'ON TRACK' : survivalPct >= 60 ? 'CAUTION' : 'HIGH RISK';
  const badgeVariant: ComputedScheduleEstimate['badgeVariant'] =
    survivalPct >= 85 ? 'success' : survivalPct >= 60 ? 'warning' : 'error';

  return {
    leg1DistanceKm,
    leg2DistanceKm,
    leg1DepartureIso: baseStartIso,
    leg1ArrivalIso,
    leg2DepartureIso,
    leg2ArrivalIso,
    expectedArrivalHhMm: formatUtcHhMm(expectedArrIso),
    cutoffHhMm: formatUtcHhMm(leg2DepartureIso),
    walkMinutes,
    scheduledBufferMinutes,
    fogAvgMinutes,
    netBufferMinutes,
    survivalPct,
    badge,
    badgeVariant,
    rationale: `${leg1DistanceKm} km on ${train1No} into ${hubCode} with +${fogAvgMinutes}m seasonal mist allowance leaves ${netBufferMinutes >= 0 ? `+${netBufferMinutes}m` : `${netBufferMinutes}m`} net margin (${walkMinutes}m walk) for ${train2No}.`,
  };
}

export function buildBaselineRiskFromSchedule(
  journey: Journey
): JourneyRisk {
  const leg1 = journey.legs[0];
  const leg2 = journey.legs[1];
  const isConnecting = journey.legs.length >= 2 && Boolean(leg2);
  const hubCode = isConnecting
    ? leg1?.toStationCode || leg2?.fromStationCode || ''
    : '';
  const est = computeTrainSchedule({
    mode: isConnecting ? 'connecting' : 'single',
    fromCode: leg1?.fromStationCode || journey.originStationCode,
    toCode: isConnecting
      ? leg2?.toStationCode || journey.destinationStationCode
      : leg1?.toStationCode || journey.destinationStationCode,
    hubCode,
    train1No: leg1?.trainNo || '12000',
    train2No: leg2?.trainNo || '',
    serviceDate: leg1?.serviceDate || new Date().toISOString().slice(0, 10),
  });

  // Prefer actual leg scheduled times if distinct from legacy 09:00/09:26 defaults
  const scheduledArr = leg1?.scheduledArrival || est.leg1ArrivalIso;
  const scheduledDep2 = leg2?.scheduledDeparture || est.leg2DepartureIso || undefined;
  let scheduledBuffer = est.scheduledBufferMinutes;
  if (scheduledArr && scheduledDep2) {
    const diff = Math.round((Date.parse(scheduledDep2) - Date.parse(scheduledArr)) / 60_000);
    if (!Number.isNaN(diff) && diff > 0) {
      scheduledBuffer = diff;
    }
  }
  const walkMin = isConnecting ? est.walkMinutes : 0;
  const netBuffer = isConnecting ? scheduledBuffer - walkMin : est.scheduledBufferMinutes;

  return {
    journeyId: journey.journeyId,
    evaluatedAt: new Date().toISOString().replace('.000Z', 'Z'),
    overallRiskLevel:
      est.survivalPct >= 85
        ? 'ON_TRACK'
        : est.survivalPct >= 60
          ? 'CAUTION'
          : 'HIGH_RISK',
    survivalProbability: Number((est.survivalPct / 100).toFixed(2)),
    survivalPercentage: est.survivalPct,
    missProbability: Number((1 - est.survivalPct / 100).toFixed(2)),
    riskScore: 100 - est.survivalPct,
    criticalLegIndex: 1,
    nextLegIndex: isConnecting ? 2 : undefined,
    connectionStationCode: hubCode || undefined,
    scheduledBufferMinutes: scheduledBuffer,
    projectedBufferMinutes: netBuffer,
    requiredTransferMinutes: walkMin,
    inboundDelayMinutes: 0,
    fogSeverity: 'NONE',
    freshnessTier: undefined,
    showAsLive: false,
    projectedArrivalA1: scheduledArr,
    projectedDepartureD2: scheduledDep2,
    recommendation: isConnecting
      ? est.survivalPct < 60
        ? 'CONSIDER_PLAN_B'
        : 'PROCEED'
      : 'PROCEED',
  };
}
