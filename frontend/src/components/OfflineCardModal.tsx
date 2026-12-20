import React from 'react';
import type { Translations } from '../i18n';
import type { OfflineSnapshot } from '../types';

interface OfflineCardModalProps {
  t: Translations;
  open: boolean;
  snapshot: OfflineSnapshot | null;
  onClose: () => void;
}

export const OfflineCardModal: React.FC<OfflineCardModalProps> = ({
  t,
  open,
  snapshot,
  onClose,
}) => {
  if (!open) return null;

  const isOffline = typeof navigator !== 'undefined' && navigator.onLine === false;

  return (
    <div
      className="ct-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Offline Cached Snapshot"
    >
      <div className="ct-modal-panel ct-stack-md">
        <header className="ct-card-head">
          <div className="ct-stack-xs">
            <span className="ct-label-sm ct-muted">{t.offline.eyebrow}</span>
            <h2 className="ct-title-lg">{t.offline.title}</h2>
          </div>
          <button
            type="button"
            className="ct-btn ct-btn-secondary ct-btn-sm"
            onClick={onClose}
          >
            {t.nav.close}
          </button>
        </header>

        {!snapshot ? (
          <div className="ct-empty-panel">{t.offline.empty}</div>
        ) : (
          <>
            <div className="ct-banner ct-banner-warning ct-stack-xs">
              <strong className="ct-title-md">
                {isOffline ? t.offline.offlinePrefix : ''}
                {t.offline.lastKnown} ({snapshot.cachedAt.slice(11, 19)} UTC)
              </strong>
              <span className="ct-body-md">{t.offline.disclaimer}</span>
            </div>

            <div className="ct-card ct-stack-sm">
              <div className="ct-card-head">
                <div className="ct-stack-xs">
                  <span className="ct-mono-sm ct-muted">{t.offline.cachedJourney}</span>
                  <h3 className="ct-title-lg">
                    {snapshot.journey.title ||
                      `${snapshot.journey.originStationCode} → ${snapshot.journey.destinationStationCode}`}
                  </h3>
                </div>
                <span className="ct-pill ct-pill-neutral ct-mono">
                  STALE · {snapshot.cachedAt.slice(11, 16)}
                </span>
              </div>

              <div className="ct-metrics-2">
                <div className="ct-metric-tile">
                  <span className="ct-label-sm ct-muted">{t.offline.lastKnownSurvival}</span>
                  <span className="ct-mono-md">
                    {snapshot.risk
                      ? `${Math.round(snapshot.risk.survivalPercentage)}% · ${snapshot.risk.overallRiskLevel.replace(/_/g, ' ')}`
                      : 'ON TRACK'}
                  </span>
                </div>
                <div className="ct-metric-tile">
                  <span className="ct-label-sm ct-muted">{t.offline.projectedBuffer}</span>
                  <span className="ct-mono-md">
                    {snapshot.risk
                      ? `${snapshot.risk.projectedBufferMinutes.toFixed(0)} min`
                      : '—'}
                  </span>
                </div>
              </div>

              <div className="ct-surface-box ct-stack-xs">
                <span className="ct-label-sm ct-muted">{t.offline.savedLegs}</span>
                {snapshot.journey.legs.map((leg) => (
                  <div key={leg.legIndex} className="ct-mono-sm">
                    {t.journey.train} {leg.trainNo} · {leg.fromStationCode} → {leg.toStationCode}{' '}
                    ({leg.scheduledDeparture ? leg.scheduledDeparture.slice(11, 16) : '--:--'} →{' '}
                    {leg.scheduledArrival ? leg.scheduledArrival.slice(11, 16) : '--:--'} UTC)
                  </div>
                ))}
              </div>
            </div>

            {snapshot.alternatives.length > 0 && (
              <div className="ct-card ct-stack-xs">
                <span className="ct-label-sm ct-muted">{t.offline.cachedTopPlanB}</span>
                <div className="ct-title-md">{snapshot.alternatives[0].summary}</div>
                <span className="ct-mono-sm ct-muted">
                  {snapshot.alternatives[0].departureTime.slice(11, 16)} UTC ·{' '}
                  {snapshot.alternatives[0].status}
                </span>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
};
