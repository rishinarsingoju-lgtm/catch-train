export interface RailwayNotice {
  trainNo: string;
  serviceDate: string;
  type: "PLATFORM_CHANGE" | "CANCELLATION" | "RESCHEDULE";
  stationCode?: string;
  oldPlatform?: string;
  newPlatform?: string;
  message: string;
  issuedAt: string; // ISO 8601 UTC
}

export interface NoticePort {
  getActiveNotices(trainNo: string, serviceDate: string): Promise<RailwayNotice[]>;
}