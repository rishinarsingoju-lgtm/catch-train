import React, { useState } from 'react';
import type { SharedPublicView, ShareResponse } from '../types';

interface ShareCircleModalProps {
  open: boolean;
  loading: boolean;
  share: ShareResponse | null;
  preview: SharedPublicView | null;
  onClose: () => void;
}

export const ShareCircleModal: React.FC<ShareCircleModalProps> = ({
  open,
  loading,
  share,
  preview,
  onClose,
}) => {
  const [copied, setCopied] = useState(false);

  if (!open) return null;

  const fullUrl = share ? `${window.location.origin}${share.shareUrl}` : '';

  const handleCopy = async () => {
    if (!fullUrl) return;
    await navigator.clipboard?.writeText(fullUrl).catch(() => undefined);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Journey Circle Share"
    >
      <div className="modal-panel">
        <div className="modal-header">
          <div>
            <span className="eyebrow">JOURNEY CIRCLE</span>
            <h2 className="modal-title">Family Live Status Link</h2>
          </div>
          <button className="btn-icon" onClick={onClose} aria-label="Close modal">
            ✕
          </button>
        </div>

        {loading ? (
          <div className="empty-state">Generating share link...</div>
        ) : share ? (
          <>
            <div className="share-box">
              <code className="share-url mono">{fullUrl}</code>
              <button className="btn btn-primary btn-sm" onClick={handleCopy}>
                {copied ? 'Copied' : 'Copy'}
              </button>
            </div>
            <div className="modal-note">
              Expires <span className="mono">{share.expiresAt.slice(0, 16).replace('T', ' ')} UTC</span>.
              PNR, coach, seat, and session credentials are omitted.
            </div>

            {preview && (
              <div className="preview-card">
                <div className="eyebrow">PUBLIC VIEW PREVIEW</div>
                <div className="preview-title">{preview.title}</div>
                <div className="preview-row">
                  <span>
                    Status: <strong className="mono">{preview.status}</strong>
                  </span>
                  <span>
                    Survival:{' '}
                    <strong className="mono">
                      {preview.latestRisk
                        ? `${preview.latestRisk.overallRiskLevel} (${Math.round(
                            preview.latestRisk.survivalPercentage ?? 0
                          )}%)`
                        : 'ON_TRACK'}
                    </strong>
                  </span>
                </div>
                <div className="preview-legs mono">
                  {preview.legs.map((leg) => (
                    <div key={leg.legIndex}>
                      Train {leg.trainNo}: {leg.fromStationCode} →{' '}
                      {leg.toStationCode}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        ) : (
          <div className="empty-state">Could not generate share link.</div>
        )}
      </div>
    </div>
  );
};
