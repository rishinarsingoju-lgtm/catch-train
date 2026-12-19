import React from 'react';
import type { PlanBAlternative } from '../types';

interface PlanBModalProps {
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

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Plan B Recovery Options"
    >
      <div className="modal-panel">
        <div className="modal-header">
          <div>
            <span className="eyebrow">ALTERNATIVE CONNECTIONS</span>
            <h2 className="modal-title">Plan B Timetable</h2>
          </div>
          <button className="btn-icon" onClick={onClose} aria-label="Close modal">
            ✕
          </button>
        </div>

        <p className="modal-note">
          Both your original train and backup candidate remain tracked until you
          confirm external IRCTC booking.
        </p>

        {selectedRedirectUrl && (
          <div className="redirect-banner">
            <span>External IRCTC search ready:</span>
            <a
              href={selectedRedirectUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="btn btn-primary btn-sm"
            >
              Open IRCTC ↗
            </a>
          </div>
        )}

        {loading ? (
          <div className="empty-state">Checking feasible alternatives...</div>
        ) : alternatives.length === 0 ? (
          <div className="empty-state">No backup trains available yet.</div>
        ) : (
          <div className="alt-list">
            {alternatives.map((alt) => {
              const isBusy = busyPlanId === alt.planId;
              const isBooked = alt.status === 'BOOKED';
              const isConsidering = alt.status === 'CONSIDERING';

              return (
                <div
                  key={alt.planId}
                  className={`alt-card ${isBooked ? 'alt-booked' : ''}`}
                >
                  <div className="alt-top">
                    <span className="alt-rank mono">
                      #{alt.rank} • {alt.strategy.replace(/_/g, ' ')}
                    </span>
                    <span
                      className={`badge ${
                        isBooked
                          ? 'badge-green'
                          : isConsidering
                            ? 'badge-amber'
                            : 'badge-muted'
                      }`}
                    >
                      {alt.status}
                    </span>
                  </div>
                  <div className="alt-summary">{alt.summary}</div>
                  <div className="alt-meta mono">
                    <span>DEP {alt.departureTime.slice(11, 16)} UTC</span>
                    <span>•</span>
                    <span>CONF {Math.round(alt.confidenceScore * 100)}%</span>
                    {alt.estimatedCost && (
                      <>
                        <span>•</span>
                        <span>₹{alt.estimatedCost.amount}</span>
                      </>
                    )}
                  </div>

                  <div className="alt-actions">
                    <a
                      href={alt.irctcRedirectUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      onClick={() => onSelect(alt.planId)}
                      className="btn btn-secondary btn-sm"
                    >
                      Book on IRCTC ↗
                    </a>
                    {!isBooked && (
                      <button
                        className="btn btn-primary btn-sm"
                        disabled={isBusy}
                        onClick={() => onConfirmBooked(alt.planId)}
                      >
                        {isBusy ? 'Confirming...' : "I've Booked"}
                      </button>
                    )}
                    {isBooked && alt.bookingRef && (
                      <span className="badge badge-dark mono">
                        REF {alt.bookingRef}
                      </span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
