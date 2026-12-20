import React, { useState } from 'react';
import type { Translations } from '../i18n';
import type { AlertItem, AlertState } from '../types';

interface AlertsViewProps {
  t: Translations;
  alerts: AlertItem[];
  ackingId: string | null;
  onAcknowledge: (alertId: string) => void;
  onOpenPlanB: () => void;
}

const STATE_ORDER: AlertState[] = [
  'ESCALATED',
  'OPEN',
  'SEEN',
  'ACKED',
  'ACTED',
  'EXPIRED',
];

function stateBadgeClass(state: AlertState): string {
  switch (state) {
    case 'ESCALATED':
      return 'ct-pill-error-solid';
    case 'OPEN':
      return 'ct-pill-warning';
    case 'SEEN':
      return 'ct-pill-neutral';
    case 'ACKED':
    case 'ACTED':
      return 'ct-pill-success';
    case 'EXPIRED':
    default:
      return 'ct-pill-neutral';
  }
}

export const AlertsView: React.FC<AlertsViewProps> = ({
  t,
  alerts,
  ackingId,
  onAcknowledge,
  onOpenPlanB,
}) => {
  const [filter, setFilter] = useState<'all' | 'active'>('all');

  const isActiveState = (st: AlertState) =>
    st === 'OPEN' || st === 'SEEN' || st === 'ESCALATED';

  const visibleAlerts =
    filter === 'active'
      ? alerts.filter((a) => isActiveState((a.state || a.status) as AlertState))
      : alerts;

  const grouped = STATE_ORDER.map((state) => ({
    state,
    items: visibleAlerts.filter(
      (a) => ((a.state || a.status) as AlertState) === state
    ),
  })).filter((g) => g.items.length > 0);

  const activeCount = alerts.filter((a) =>
    isActiveState((a.state || a.status) as AlertState)
  ).length;

  return (
    <div className="ct-stack-md">
      <header className="ct-card-head">
        <div className="ct-stack-xs">
          <h1 className="ct-title-lg">{t.alerts.title}</h1>
          <span className="ct-body-md ct-muted">{t.alerts.subtitle}</span>
        </div>

        <div className="ct-segmented">
          <button
            type="button"
            className={`ct-seg-btn ${filter === 'all' ? 'active' : ''}`}
            onClick={() => setFilter('all')}
          >
            {t.alerts.all} ({alerts.length})
          </button>
          <button
            type="button"
            className={`ct-seg-btn ${filter === 'active' ? 'active' : ''}`}
            onClick={() => setFilter('active')}
          >
            {t.alerts.active} ({activeCount})
          </button>
        </div>
      </header>

      {visibleAlerts.length === 0 ? (
        <div className="ct-card ct-empty-panel">
          <span className="ct-label ct-muted">{t.alerts.allClear}</span>
          <p className="ct-body-md ct-muted">{t.alerts.emptyDesc}</p>
        </div>
      ) : (
        <div className="ct-stack-md">
          {grouped.map((group) => (
            <section key={group.state} className="ct-stack-xs">
              <div className="ct-group-label ct-mono-sm ct-muted">
                {group.state} ({group.items.length})
              </div>
              {group.items.map((alert) => {
                const state = (alert.state || alert.status) as AlertState;
                const canAck = isActiveState(state);
                const borderCls =
                  state === 'ESCALATED'
                    ? 'ct-card-error'
                    : state === 'OPEN'
                      ? 'ct-card-warning'
                      : '';

                return (
                  <article
                    key={alert.alertId}
                    className={`ct-card ${borderCls} ct-stack-xs`}
                  >
                    <div className="ct-card-head">
                      <span className="ct-mono-sm ct-muted">
                        {alert.type.replace(/_/g, ' ')} ·{' '}
                        {alert.triggeredAt.slice(11, 19)} UTC
                      </span>
                      <span className={`ct-pill ${stateBadgeClass(state)} ct-mono`}>
                        {state}
                      </span>
                    </div>

                    <div className="ct-card-head">
                      <div className="ct-stack-xs">
                        <h2 className="ct-title-md">{alert.title}</h2>
                        <p className="ct-body-md ct-muted">{alert.message}</p>
                      </div>

                      <div className="ct-row-wrap">
                        {state === 'ESCALATED' && (
                          <button
                            type="button"
                            className="ct-btn ct-btn-danger ct-btn-sm"
                            onClick={onOpenPlanB}
                          >
                            {t.journey.planB}
                          </button>
                        )}
                        {canAck && (
                          <button
                            type="button"
                            className="ct-btn ct-btn-primary ct-btn-sm"
                            disabled={ackingId === alert.alertId}
                            onClick={() => onAcknowledge(alert.alertId)}
                          >
                            {ackingId === alert.alertId
                              ? t.journey.saving
                              : t.journey.acknowledge}
                          </button>
                        )}
                      </div>
                    </div>
                  </article>
                );
              })}
            </section>
          ))}
        </div>
      )}
    </div>
  );
};
