import React from 'react';
import type { Translations } from '../i18n';
import type { AlertItem, FreshnessTier, Journey, JourneyRisk } from '../types';

interface MyJourneyViewProps {
  t: Translations;
  journey: Journey | null;
  risk: JourneyRisk | null;
  alerts: AlertItem[];
  ackingId: string | null;
  cachedAt: string | null;
  onGoHome: () => void;
  onAcknowledgeAlert: (alertId: string) => void;
  onOpenPlanB: () => void;
  onOpenStationAssist: () => void;
  onOpenShare: () => void;
  onOpenOfflineCard: () => void;
}

function getRiskVisuals(risk: JourneyRisk | null): {
  pct: number;
  label: string;
  stroke: string;
  badgeCls: string;
  numberCls: string;
} {
  const pct = risk ? Math.round(risk.survivalPercentage) : 92;
  const level = risk?.overallRiskLevel ?? 'ON_TRACK';
  if (level === 'MISSED' || level === 'CRITICAL' || level === 'HIGH_RISK' || pct < 60) {
    return {
      pct,
      label: level.replace(/_/g, ' '),
      stroke: '#B53636',
      badgeCls: 'ct-pill-error',
      numberCls: 'ct-crimson',
    };
  }
  if (level === 'CAUTION' || pct < 85) {
    return {
      pct,
      label: 'CAUTION',
      stroke: '#9A5B13',
      badgeCls: 'ct-pill-warning',
      numberCls: 'ct-amber',
    };
  }
  return {
    pct,
    label: 'ON TRACK',
    stroke: '#236B4E',
    badgeCls: 'ct-pill-success',
    numberCls: 'ct-green',
  };
}

function getFreshnessVisuals(tier?: FreshnessTier): {
  text: string;
  cls: string;
  dotColor: string;
  modeLabel: string;
} {
  switch (tier) {
    case 'FRESH':
      return {
        text: 'FRESH · LIVE',
        cls: 'ct-pill-success',
        dotColor: '#236B4E',
        modeLabel: 'LIVE TELEMETRY',
      };
    case 'SLIGHTLY_STALE':
      return {
        text: 'SLIGHTLY STALE · 2–5M',
        cls: 'ct-pill-warning',
        dotColor: '#9A5B13',
        modeLabel: 'RECENT CACHE',
      };
    case 'ESTIMATED':
      return {
        text: 'ESTIMATED · 5–15M',
        cls: 'ct-pill-warning',
        dotColor: '#9A5B13',
        modeLabel: 'ESTIMATED CORRIDOR',
      };
    case 'BLACKOUT':
      return {
        text: 'BLACKOUT · >15M',
        cls: 'ct-pill-error',
        dotColor: '#B53636',
        modeLabel: 'LAST KNOWN SNAPSHOT',
      };
    default:
      return {
        text: 'SCHEDULED',
        cls: 'ct-pill-neutral',
        dotColor: '#236B4E',
        modeLabel: 'AWAITING LIVE PING',
      };
  }
}

export const MyJourneyView: React.FC<MyJourneyViewProps> = ({
  t,
  journey,
  risk,
  alerts,
  ackingId,
  cachedAt,
  onGoHome,
  onAcknowledgeAlert,
  onOpenPlanB,
  onOpenStationAssist,
  onOpenShare,
  onOpenOfflineCard,
}) => {
  if (!journey) {
    return (
      <div className="ct-stack-lg">
        <header className="ct-page-header">
          <h1 className="ct-headline-md">{t.nav.journey}</h1>
          <p className="ct-body-md ct-muted">{t.journey.liveCockpit}</p>
        </header>

        <section className="ct-card ct-empty-panel">
          <span className="ct-label ct-muted">{t.journey.noActive}</span>
          <h2 className="ct-title-lg">{t.journey.planTitle}</h2>
          <p className="ct-body-md ct-muted">{t.journey.planDesc}</p>
          <button
            type="button"
            className="ct-btn ct-btn-primary"
            onClick={onGoHome}
          >
            {t.journey.planCta}
          </button>
        </section>
      </div>
    );
  }

  const vis = getRiskVisuals(risk);
  const freshness = getFreshnessVisuals(risk?.freshnessTier);
  const leg1 = journey.legs[0];
  const leg2 = journey.legs[1];
  const isConnecting = journey.legs.length >= 2;

  const stn1 = leg1?.fromStationCode || journey.originStationCode;
  const stn2 = isConnecting
    ? leg1?.toStationCode || leg2?.fromStationCode || 'HUB'
    : leg1?.toStationCode || journey.destinationStationCode;
  const stn3 = isConnecting ? leg2?.toStationCode || journey.destinationStationCode : null;

  const activeTier1Alert = alerts.find((a) => {
    const st = a.state || a.status;
    return st === 'OPEN' || st === 'SEEN' || st === 'ESCALATED';
  });

  const delayMin = risk?.inboundDelayMinutes ?? 0;
  const bufferMin = risk?.projectedBufferMinutes ?? 16;
  const walkMin = risk?.requiredTransferMinutes ?? 10;
  const fogActive = Boolean(risk?.fogSeverity && risk.fogSeverity !== 'NONE');

  // Position train along leg 1 segment (x: 70 -> 410 if connecting, else 70 -> 610)
  const segEndX = isConnecting ? 410 : 610;
  const progress = Math.min(0.86, Math.max(0.28, 0.72 - Math.min(delayMin, 35) / 100));
  const trainX = 70 + (segEndX - 70) * progress;
  const trainY = isConnecting ? 130 + (205 - 130) * progress : 150;

  return (
    <div className="ct-stack-md">
      <header className="ct-card-head">
        <div className="ct-row-wrap">
          <h1 className="ct-title-lg">{t.journey.liveCockpit}</h1>
          <span className="ct-mono-sm ct-muted">
            {leg1?.trainNo}
            {leg2 ? ` → ${leg2.trainNo}` : ''}
          </span>
        </div>
        {journey.status === 'RECOVERING' && (
          <span className="ct-pill ct-pill-terracotta">
            {t.journey.recoveringBadge}
          </span>
        )}
      </header>

      {/* Tier-1 Warning Banner when survival < 60% */}
      {risk && risk.survivalPercentage < 60 && (
        <section
          aria-label="Connection disruption alert"
          className="ct-banner ct-banner-error ct-banner-split"
          role="status"
        >
          <div className="ct-stack-xs">
            <div className="ct-row-wrap">
              <strong className="ct-title-md">
                {activeTier1Alert?.title || t.journey.connectionAtRisk}
              </strong>
              <span className="ct-pill ct-pill-error-solid ct-mono">
                {vis.pct}%
              </span>
            </div>
            <p className="ct-body-md">
              {activeTier1Alert?.message ||
                `+${delayMin.toFixed(0)} ${t.journey.delaySuffix} (${stn2}).`}
            </p>
          </div>
          <div className="ct-row-wrap">
            {activeTier1Alert && (
              <button
                type="button"
                className="ct-btn ct-btn-secondary ct-btn-sm"
                disabled={ackingId === activeTier1Alert.alertId}
                onClick={() => onAcknowledgeAlert(activeTier1Alert.alertId)}
              >
                {ackingId === activeTier1Alert.alertId
                  ? t.journey.saving
                  : t.journey.acknowledge}
              </button>
            )}
            <button
              type="button"
              className="ct-btn ct-btn-danger ct-btn-sm"
              onClick={onOpenPlanB}
            >
              {t.journey.planBShort}
            </button>
          </div>
        </section>
      )}

      {/* Cockpit Grid: Cartographic Map (7 cols) + Connection Intelligence (5 cols) */}
      <div className="ct-cockpit-grid">
        <section aria-label="Live railway route map" className="ct-card ct-map-panel">
          <div className="ct-card-head">
            <div className="ct-row-wrap">
              <span
                className="ct-dot"
                style={{ backgroundColor: freshness.dotColor }}
                aria-hidden="true"
              />
              <span className="ct-mono-sm">{freshness.modeLabel}</span>
            </div>
            <span className="ct-mono-sm ct-muted">
              {risk?.evaluatedAt
                ? `${risk.evaluatedAt.slice(11, 16)} UTC`
                : t.journey.awaitingTelemetry}
            </span>
          </div>

          <div className="ct-map-frame">
            <svg
              viewBox="0 0 680 268"
              className="ct-svg-block"
              role="img"
              aria-label={`Railway corridor map ${journey.title || ''}`}
            >
              <defs>
                <pattern
                  id="ct-grid-light"
                  width="34"
                  height="34"
                  patternUnits="userSpaceOnUse"
                >
                  <path
                    d="M 34 0 L 0 0 0 34"
                    fill="none"
                    stroke="#E5E1D6"
                    strokeWidth="1"
                  />
                </pattern>
              </defs>
              <rect width="680" height="268" fill="#FAF9F5" />
              <rect width="680" height="268" fill="url(#ct-grid-light)" />

              {fogActive && (
                <>
                  <ellipse
                    cx="260"
                    cy="158"
                    rx="94"
                    ry="34"
                    fill="#9A5B13"
                    fillOpacity="0.11"
                    stroke="#9A5B13"
                    strokeOpacity="0.45"
                    strokeDasharray="4 4"
                  />
                  <text x="260" y="114" textAnchor="middle" className="ct-svg-mono-amber">
                    FOG CORRIDOR · {risk?.fogSeverity}
                  </text>
                </>
              )}

              {isConnecting ? (
                <>
                  {/* Upcoming Leg 2 */}
                  <path
                    d="M 410 205 L 620 72"
                    fill="none"
                    stroke="#767268"
                    strokeWidth="2.5"
                    strokeDasharray="6 5"
                  />
                  {/* Remaining Leg 1 */}
                  <path
                    d={`M ${trainX} ${trainY} L 410 205`}
                    fill="none"
                    stroke={vis.stroke}
                    strokeWidth="3.5"
                    strokeLinecap="round"
                  />
                  {/* Completed Leg 1 */}
                  <path
                    d={`M 70 130 L ${trainX} ${trainY}`}
                    fill="none"
                    stroke="#191918"
                    strokeWidth="4"
                    strokeLinecap="round"
                  />
                </>
              ) : (
                <>
                  <path
                    d={`M ${trainX} 150 L 610 150`}
                    fill="none"
                    stroke={vis.stroke}
                    strokeWidth="3.5"
                    strokeLinecap="round"
                  />
                  <path
                    d={`M 70 150 L ${trainX} 150`}
                    fill="none"
                    stroke="#191918"
                    strokeWidth="4"
                    strokeLinecap="round"
                  />
                </>
              )}

              {/* Origin */}
              <circle
                cx="70"
                cy={isConnecting ? 130 : 150}
                r="5.5"
                fill="#FAF9F5"
                stroke="#191918"
                strokeWidth="2.5"
              />
              <text
                x="70"
                y={isConnecting ? 112 : 132}
                textAnchor="middle"
                className="ct-svg-stn"
              >
                {stn1}
              </text>

              {isConnecting ? (
                <>
                  <circle
                    cx="410"
                    cy="205"
                    r="8"
                    fill="#FAF9F5"
                    stroke={vis.stroke}
                    strokeWidth="2.5"
                  />
                  <circle cx="410" cy="205" r="3" fill={vis.stroke} />
                  <text x="410" y="232" textAnchor="middle" className="ct-svg-stn">
                    {stn2} · INTERCHANGE
                  </text>

                  <circle
                    cx="620"
                    cy="72"
                    r="6"
                    fill="#F2EFE9"
                    stroke="#191918"
                    strokeWidth="2"
                  />
                  <text x="620" y="54" textAnchor="middle" className="ct-svg-stn">
                    {stn3}
                  </text>
                </>
              ) : (
                <>
                  <circle
                    cx="610"
                    cy="150"
                    r="6"
                    fill="#F2EFE9"
                    stroke="#191918"
                    strokeWidth="2"
                  />
                  <text x="610" y="132" textAnchor="middle" className="ct-svg-stn">
                    {stn2}
                  </text>
                </>
              )}

              {/* Live Train Marker */}
              <g transform={`translate(${trainX}, ${trainY})`}>
                <circle cx="0" cy="0" r="11" fill="#B85D3B" fillOpacity="0.22" />
                <circle cx="0" cy="0" r="6" fill="#B85D3B" stroke="#FFFFFF" strokeWidth="2" />
                <rect
                  x="-36"
                  y="-30"
                  width="72"
                  height="18"
                  rx="4"
                  fill="#FFFFFF"
                  stroke="#B85D3B"
                  strokeWidth="1.2"
                />
                <text x="0" y="-18" textAnchor="middle" className="ct-svg-mono">
                  {leg1?.trainNo}
                </text>
              </g>
            </svg>
          </div>

          <div className="ct-card-head ct-muted">
            <div className="ct-row-wrap">
              <span className="ct-legend-item">
                <span className="ct-swatch-dark" /> {t.journey.done}
              </span>
              <span className="ct-legend-item">
                <span className="ct-swatch-status" style={{ backgroundColor: vis.stroke }} />
                {t.journey.active}
              </span>
              <span className="ct-legend-item">
                <span className="ct-swatch-terra" /> {t.journey.train}
              </span>
            </div>
            <span className="ct-mono-sm">
              {delayMin > 0
                ? `+${delayMin.toFixed(0)} ${t.journey.delaySuffix}`
                : t.journey.onSchedule}
            </span>
          </div>
        </section>

        {/* Connection Intelligence Panel */}
        <section
          aria-label="Connection intelligence panel"
          className="ct-card ct-stack-sm"
        >
          <div className="ct-card-head">
            <span className="ct-label-sm ct-muted">{t.journey.survivalProb}</span>
            <span className={`ct-pill ${freshness.cls} ct-mono`}>{freshness.text}</span>
          </div>

          <div className="ct-prob-row">
            <span className={`ct-display-lg ct-mono ${vis.numberCls}`}>{vis.pct}%</span>
            <span className={`ct-pill ${vis.badgeCls}`}>{vis.label}</span>
          </div>

          <div className="ct-spark-box">
            <div className="ct-card-head">
              <span className="ct-label-md ct-muted">{t.journey.connectionMargin}</span>
              <span className="ct-mono-sm">{risk?.recommendation ?? 'PROCEED'}</span>
            </div>
            <div className="ct-progress-track">
              <div
                className="ct-progress-fill"
                style={{
                  width: `${Math.min(100, Math.max(4, vis.pct))}%`,
                  backgroundColor: vis.stroke,
                }}
              />
            </div>
          </div>

          <div className="ct-metrics-2">
            <div className="ct-metric-tile">
              <span className="ct-label-sm ct-muted">
                {leg1?.trainNo} {t.journey.estArr}
              </span>
              <span className="ct-mono-md">
                {(risk?.projectedArrivalA1 || leg1?.scheduledArrival || '').slice(11, 16) || '--:--'}
                {delayMin > 0 ? ` (+${delayMin.toFixed(0)}m)` : ''}
              </span>
            </div>
            <div className="ct-metric-tile">
              <span className="ct-label-sm ct-muted">
                {leg2 ? `${leg2.trainNo} ${t.journey.dep}` : t.journey.arrivalTarget}
              </span>
              <span className="ct-mono-md">
                {(leg2?.scheduledDeparture || leg1?.scheduledArrival || '').slice(11, 16) || '--:--'} UTC
              </span>
            </div>
            <div className="ct-metric-tile">
              <span className="ct-label-sm ct-muted">{t.journey.transferWalk}</span>
              <span className="ct-mono-md">{walkMin.toFixed(0)} min</span>
            </div>
            <div className="ct-metric-tile">
              <span className="ct-label-sm ct-muted">{t.journey.netBuffer}</span>
              <span
                className={`ct-mono-md ${bufferMin < 0 ? 'ct-crimson' : 'ct-green'}`}
              >
                {bufferMin >= 0 ? `+${bufferMin.toFixed(0)}` : bufferMin.toFixed(0)} min
              </span>
            </div>
          </div>
        </section>
      </div>

      {/* 4 Contextual Journey Modules */}
      <section aria-label="Contextual journey modules" className="ct-modules-grid">
        <button
          type="button"
          className="ct-module-card"
          onClick={onOpenStationAssist}
        >
          <div className="ct-card-head">
            <span className="ct-title-md">{t.journey.stationAssist}</span>
            <span className="ct-mono-sm ct-terracotta">MAP</span>
          </div>
          <p className="ct-label-md ct-muted">
            {stn2} {t.journey.stationAssistDesc}
          </p>
        </button>

        <button
          type="button"
          className={`ct-module-card ${vis.pct < 60 ? 'ct-module-alert' : ''}`}
          onClick={onOpenPlanB}
        >
          <div className="ct-card-head">
            <span className="ct-title-md">{t.journey.planB}</span>
            <span className={`ct-mono-sm ${vis.pct < 60 ? 'ct-crimson' : 'ct-terracotta'}`}>
              BACKUP
            </span>
          </div>
          <p className="ct-label-md ct-muted">{t.journey.planBDesc}</p>
        </button>

        <button
          type="button"
          className="ct-module-card"
          onClick={onOpenShare}
        >
          <div className="ct-card-head">
            <span className="ct-title-md">{t.journey.journeyCircle}</span>
            <span className="ct-mono-sm ct-terracotta">SHARE</span>
          </div>
          <p className="ct-label-md ct-muted">{t.journey.journeyCircleDesc}</p>
        </button>

        <button
          type="button"
          className="ct-module-card"
          onClick={onOpenOfflineCard}
        >
          <div className="ct-card-head">
            <span className="ct-title-md">{t.journey.offlineCard}</span>
            <span className="ct-mono-sm ct-muted">CACHE</span>
          </div>
          <p className="ct-label-md ct-muted">
            {cachedAt
              ? `${t.journey.savedPrefix} ${cachedAt.slice(11, 16)} UTC`
              : t.journey.offlineCardDesc}
          </p>
        </button>
      </section>
    </div>
  );
};
