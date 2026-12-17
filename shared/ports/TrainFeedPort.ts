import type { TelemetrySource } from "../schemas/dynamodb";

export interface TrainPosition {
  trainNo: string;
  serviceDate: string; // YYYY-MM-DD (originating date)
  lat: number;
  lng: number;
  speedKmph: number;
  observedAt: string;  // ISO 8601 UTC
  source: TelemetrySource;
  isSimulated: boolean;
}

export interface TrainFeedPort {
  getLatestPosition(trainNo: string, serviceDate: string): Promise<TrainPosition | null>;
}