export interface WeatherSnapshot {
  visibilityMeters: number;
  fogRiskScore: number; // 0 (clear) to 1 (dense fog)
  observedAt: string;   // ISO 8601 UTC
}

export interface WeatherPort {
  getVisibility(lat: number, lng: number): Promise<WeatherSnapshot | null>;
}