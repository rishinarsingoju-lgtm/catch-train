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
  const h = hashCode(code || 'RAIL');
  const lat = 14.5 + (h % 1300) / 100;
  const lng = 74.0 + ((h >>> 8) % 1200) / 100;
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

export function formatUtcHhMm(iso: string | undefined): string {
  if (!iso || iso.length < 16) return '—';
  return iso.slice(11, 16);
}
