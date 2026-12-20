import React from 'react';
import type { Translations } from '../i18n';
import type { PlanBAlternative } from '../types';

interface PlanBModalProps {
  t: Translations;
  open: boolean;
  loading: boolean;
  alternatives: PlanBAlternative[];
  selectedRedirectUrl: string | null;
  busyPlanId: string | null;
  onClose: () => void;
  onSelect: (planId: string) => void;
  onConfirmBooked: (planId: string) => void;
}

export const PlanBModal: React.FC<PlanBModalProps> = ({
  t,
  open,
  loading,
  alternatives,
  selectedRedirectUrl,
  busyPlanId,
  onClose,
  onSelect,
  onConfirmBooked,
}) => {
  if (!open) return null;

  const hasConsidering = alternatives.some((a) => a.status === 'CONSIDERING');
  const hasBooked = alternatives.some((a) => a.status === 'BOOKED');

  return (
    <div
      className="ct-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Plan B Recovery"
    >
      <div className="ct-modal-panel ct-stack-md">
        <header className="ct-card-head">
          <div className="ct-stack-xs">
            <span className="ct-label-sm ct-muted">{t.planB.eyebrow}</span>
            <h2 className="ct-title-lg">{t.planB.title}</h2>
          </div>
          <button
            type="button"
            className="ct-btn ct-btn-secondary ct-btn-sm"
            onClick={onClose}
          >
            {t.nav.close}
          </button>
        </header>

        {/* Lifecycle bar */}
        <div className="ct-surface-box ct-row-wrap">
          <span className="ct-pill ct-pill-neutral">1. SUGGESTED</span>
          <span className="ct-muted">→</span>
          <span
            className={`ct-pill ${
              hasConsidering || hasBooked ? 'ct-pill-warning' : 'ct-pill-neutral'
            }`}
          >
            2. CONSIDERING
          </span>
          <span className="ct-muted">→</span>
          <span
            className={`ct-pill ${hasBooked ? 'ct-pill-success' : 'ct-pill-neutral'}`}
          >
            3. BOOKED
          </span>
        </div>

        <p className="ct-body-md ct-muted">{t.planB.note}</p>

        {selectedRedirectUrl && (
          <div className="ct-banner ct-banner-terracotta ct-banner-split">
            <span>{t.planB.redirectReady}</span>
            <a
              href={selectedRedirectUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="ct-btn ct-btn-primary ct-btn-sm"
            >
              {t.planB.continueIrctc}
            </a>
          </div>
        )}

        {loading ? (
          <div className="ct-empty-panel">{t.planB.loading}</div>
        ) : alternatives.length === 0 ? (
          <div className="ct-empty-panel">{t.planB.empty}</div>
        ) : (
          <div className="ct-stack-sm">
            {alternatives.map((alt, idx) => {
              const isBusy = busyPlanId === alt.planId;
              const isBooked = alt.status === 'BOOKED';
              const isConsidering = alt.status === 'CONSIDERING';

              return (
                <article
                  key={alt.planId}
                  className={`ct-card ${
                    idx === 0 || isBooked ? 'ct-card-active' : ''
                  } ct-stack-sm`}
                >
                  <div className="ct-card-head">
                    <div className="ct-stack-xs">
                      <div className="ct-row-wrap">
                        {idx === 0 && (
                          <span className="ct-pill ct-pill-terracotta">
                            {t.planB.recommended}
                          </span>
                        )}
                        <span
                          className={`ct-pill ${
                            isBooked
                              ? 'ct-pill-success'
                              : isConsidering
                                ? 'ct-pill-warning'
                                : 'ct-pill-neutral'
                          } ct-mono`}
                        >
                          {alt.status}
                        </span>
                      </div>
                      <h3 className="ct-title-md">{alt.summary}</h3>
                      <span className="ct-mono-sm ct-muted">
                        {alt.fromStationCode} → {alt.toStationCode}
                        {alt.platform ? ` (PF ${alt.platform})` : ''}
                      </span>
                    </div>

                    <div className="ct-stack-xs ct-text-right">
                      <span className="ct-mono-md">
                        {alt.departureTime.slice(11, 16)} →{' '}
                        {alt.arrivalTime.slice(11, 16)}
                      </span>
                      <span className="ct-label-md ct-green">
                        {Math.round(alt.confidenceScore * 100)}% {t.planB.feasibility}
                      </span>
                    </div>
                  </div>

                  <div className="ct-metrics-4">
                    <div className="ct-metric-tile">
                      <span className="ct-label-sm ct-muted">{t.planB.buffer}</span>
                      <span className="ct-mono-md ct-green">
                        +{alt.transferBufferMinutes.toFixed(0)}m
                      </span>
                    </div>
                    <div className="ct-metric-tile">
                      <span className="ct-label-sm ct-muted">{t.planB.seats}</span>
                      <span className="ct-mono-md">
                        {alt.seatAvailability || 'AVAILABLE'}
                      </span>
                    </div>
                    <div className="ct-metric-tile">
                      <span className="ct-label-sm ct-muted">{t.planB.duration}</span>
                      <span className="ct-mono-md">
                        {alt.totalDurationMinutes.toFixed(0)}m
                      </span>
                    </div>
                    <div className="ct-metric-tile">
                      <span className="ct-label-sm ct-muted">{t.planB.fareEst}</span>
                      <span className="ct-mono-md">
                        {alt.estimatedCost ? `₹${alt.estimatedCost.amount}` : '—'}
                      </span>
                    </div>
                  </div>

                  <footer className="ct-card-head ct-divider-top">
                    <a
                      href={alt.irctcRedirectUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      onClick={() => onSelect(alt.planId)}
                      className="ct-btn ct-btn-secondary ct-btn-sm"
                    >
                      {t.planB.continueIrctc}
                    </a>

                    {!isBooked ? (
                      <button
                        type="button"
                        className="ct-btn ct-btn-primary ct-btn-sm"
                        disabled={isBusy}
                        onClick={() => onConfirmBooked(alt.planId)}
                      >
                        {isBusy ? t.planB.confirming : t.planB.iveBooked}
                      </button>
                    ) : (
                      <span className="ct-pill ct-pill-success ct-mono">
                        {t.planB.confirmedPrefix} {alt.bookingRef}
                      </span>
                    )}
                  </footer>
                </article>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
