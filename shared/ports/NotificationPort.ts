export interface PushPayload {
  journeyId: string;
  alertId: string;
  title: string;
  message: string;
  tier: 1 | 2 | 3;
}

export interface NotificationPort {
  sendWebSocketPush(journeyId: string, payload: Record<string, unknown>): Promise<void>;
  sendTier2Push(payload: PushPayload): Promise<void>;
}