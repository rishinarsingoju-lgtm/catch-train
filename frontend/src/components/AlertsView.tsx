import React from 'react';
import type { AlertItem, AlertState } from '../types';

interface AlertsViewProps {
  alerts: AlertItem[];
  ackingId: string | null;
  onAcknowledge: (alertId: string) => void;
}

function alertBadgeClass(state: AlertState): string {
  switch (state) {
    case 'OPEN':
    case 'SEEN':
      return 'badge-amber';
    case 'ESCALATED':
      return 'badge-red';
    case 'ACKED':
    case 'ACTED':
      return 'badge-green';
    case 'EXPIRED':
    default:
      return 'badge-muted';
  }
}

export const AlertsView: React.FC<AlertsViewProps> = ({
  alerts,
  ackingId,
  onAcknowledge,
}) => {
  return (
    <div className="stack">
      <div className="page-head">
        <span className="eyebrow">ADVISORIES &amp; ESCALATIONS</span>
        <h1 className="page-title">Alerts</h1>
      </div>

      {alerts.length === 0 ? (
        <div className="card empty-state">
          No active alerts for this journey. Advisories appear here automatically
          if fog or corridor delays threaten your transfer window.
        </div>
      ) : (
        <div className="timetable-card">
          {alerts.map((alert) => {
            const state = (alert.state || alert.status) as AlertState;
            const canAck =
              state === 'OPEN' || state === 'SEEN' || state === 'ESCALATED';

            return (
              <div key={alert.alertId} className="tt-list-row">
                <div className="alt-top">
                  <span className="eyebrow">{alert.type.replace(/_/g, ' ')}</span>
                  <span className={`badge ${alertBadgeClass(state)}`}>
                    {state}
                  </span>
                </div>
                <div className="alert-title">{alert.title}</div>
                <p className="alert-msg">{alert.message}</p>
                <div className="alert-footer">
                  <span className="muted-ts mono">
                    {alert.triggeredAt.slice(0, 19).replace('T', ' ')} UTC
                  </span>
                  {canAck && (
                    <button
                      className="btn btn-primary btn-sm"
                      disabled={ackingId === alert.alertId}
                      onClick={() => onAcknowledge(alert.alertId)}
                    >
                      {ackingId === alert.alertId ? 'Saving...' : 'Acknowledge'}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
