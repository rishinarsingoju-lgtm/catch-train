import React, { useState } from 'react';
import type { Translations } from '../i18n';
import type { SharedPublicView, ShareResponse } from '../types';

interface JourneyCircleModalProps {
  t: Translations;
  open: boolean;
  loading: boolean;
  share: ShareResponse | null;
  preview: SharedPublicView | null;
  onClose: () => void;
}

export const JourneyCircleModal: React.FC<JourneyCircleModalProps> = ({
  t,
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
      className="ct-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Journey Circle Live Share"
    >
      <div className="ct-modal-panel ct-stack-md">
        <header className="ct-card-head">
          <div className="ct-stack-xs">
            <span className="ct-label-sm ct-muted">{t.circle.eyebrow}</span>
            <h2 className="ct-title-lg">{t.circle.title}</h2>
          </div>
          <button
            type="button"
            className="ct-btn ct-btn-secondary ct-btn-sm"
            onClick={onClose}
          >
            {t.nav.close}
          </button>
        </header>

        {loading ? (
          <div className="ct-empty-panel">{t.circle.generating}</div>
        ) : share ? (
          <>
            <div className="ct-surface-box ct-banner-split">
              <div className="ct-stack-xs ct-min-w-0">
                <span className="ct-label-sm ct-muted">{t.circle.tempLink}</span>
                <code className="ct-mono-md ct-terracotta ct-truncate">{fullUrl}</code>
              </div>
              <button
                type="button"
                className="ct-btn ct-btn-primary ct-btn-sm"
                onClick={() => void handleCopy()}
              >
                {copied ? t.circle.copied : t.circle.copyLink}
              </button>
            </div>

            <p className="ct-body-md ct-muted">
              {t.circle.expiresPrefix}{' '}
              <span className="ct-mono">{share.expiresAt.slice(0, 16).replace('T', ' ')} UTC</span>.{' '}
              {t.circle.privacyNote}
            </p>

            {preview && (
              <div className="ct-card ct-stack-sm">
                <div className="ct-card-head">
                  <div className="ct-stack-xs">
                    <span className="ct-label-sm ct-muted">{t.circle.publicView}</span>
                    <h3 className="ct-title-md">{preview.title}</h3>
                  </div>
                  <span className="ct-pill ct-pill-success ct-mono">
                    {preview.status}
                  </span>
                </div>

                <div className="ct-metrics-2">
                  <div className="ct-metric-tile">
                    <span className="ct-label-sm ct-muted">{t.circle.connectionSurvival}</span>
                    <span className="ct-mono-md">
                      {preview.latestRisk
                        ? `${Math.round(preview.latestRisk.survivalPercentage ?? 0)}% · ${preview.latestRisk.overallRiskLevel.replace(/_/g, ' ')}`
                        : 'ON TRACK'}
                    </span>
                  </div>
                  <div className="ct-metric-tile">
                    <span className="ct-label-sm ct-muted">{t.circle.routeLegs}</span>
                    <span className="ct-mono-md">
                      {preview.legs.map((l) => l.trainNo).join(' → ')}
                    </span>
                  </div>
                </div>
              </div>
            )}
          </>
        ) : (
          <div className="ct-empty-panel">{t.circle.error}</div>
        )}
      </div>
    </div>
  );
};
