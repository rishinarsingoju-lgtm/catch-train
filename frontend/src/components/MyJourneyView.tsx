import React, { useMemo } from 'react';
import {
  buildBaselineRiskFromSchedule,
  formatUtcHhMm,
  haversineKm,
} from '../data/stationsGeo';
import type { Translations } from '../i18n';
import type { AlertItem, FreshnessTier, Journey, JourneyRisk } from '../types';
import { CorridorLeafletMap } from './CorridorLeafletMap';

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

function getRiskVisuals(risk: JourneyRisk): {
  pct: number;
  label: string;
  stroke: string;
  badgeCls: string;
  numberCls: string;
} {
  const pct = Math.round(risk.survivalPercentage);
  const level = risk.overallRiskLevel;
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

function getFreshnessVisuals(
  risk: JourneyRisk,
  hasLiveOrSimTelemetry: boolean
): {
  text: string;
  cls: string;
  dotColor: string;
  modeLabel: string;
} {
  if (!hasLiveOrSimTelemetry) {
    return {
      text: 'SCHEDULED · ESTIMATED',
      cls: 'ct-pill-neutral',
      dotColor: '#5E5B54',
      modeLabel: 'SCHEDULED CORRIDOR',
    };
  }

  const tier: FreshnessTier | undefined = risk.freshnessTier;
  switch (tier) {
    case 'BLACKOUT':
      return {
        text: 'BLACKOUT · >15M',
        cls: 'ct-pill-error',
        dotColor: '#B53636',
        modeLabel: 'LAST KNOWN SNAPSHOT',
      };
    case 'SLIGHTLY_STALE':
      return {
        text: 'SLIGHTLY STALE · 2–5M',
        cls: 'ct-pill-warning',
        dotColor: '#9A5B13',
        modeLabel: 'RECENT TELEMETRY',
      };
    case 'ESTIMATED':
      return {
        text: 'ESTIMATED · 5–15M',
        cls: 'ct-pill-warning',
        dotColor: '#9A5B13',
        modeLabel: 'ESTIMATED CORRIDOR',
      };
    case 'FRESH':
    default:
      return {
        text: 'FRESH · LIVE',
        cls: 'ct-pill-success',
        dotColor: '#236B4E',
        modeLabel: 'LIVE TELEMETRY',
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
  const baselineRisk = useMemo(
    () => (journey ? buildBaselineRiskFromSchedule(journey) : null),
    [journey]
  );

  if (!journey || !baselineRisk) {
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

  // Prefer live/simulated risk from backend/simulator; otherwise fall back cleanly to distinct schedule baseline
  const hasLiveOrSimTelemetry = Boolean(
    risk &&
      (risk.showAsLive ||
        risk.freshnessTier === 'FRESH' ||
        risk.freshnessTier === 'SLIGHTLY_STALE' ||
        risk.freshnessTier === 'BLACKOUT' ||
        risk.inboundDelayMinutes > 0 ||
        (risk.fogSeverity && risk.fogSeverity !== 'NONE'))
  );

  const effectiveRisk: JourneyRisk = risk ?? baselineRisk;
  const vis = getRiskVisuals(effectiveRisk);
  const freshness = getFreshnessVisuals(effectiveRisk, hasLiveOrSimTelemetry);

  const leg1 = journey.legs[0];
  const leg2 = journey.legs[1];
  const isConnecting = journey.legs.length >= 2 && Boolean(leg2);

  const stn1 = leg1?.fromStationCode || journey.originStationCode;
  const stn2 = isConnecting
    ? leg1?.toStationCode || leg2?.fromStationCode || 'HUB'
    : leg1?.toStationCode || journey.destinationStationCode;
  const stn3 = isConnecting
    ? leg2?.toStationCode || journey.destinationStationCode
    : null;

  const leg1Km = haversineKm(stn1, stn2);
  const leg2Km = stn3 ? haversineKm(stn2, stn3) : 0;

  const activeTier1Alert = alerts.find((a) => {
    const st = a.state || a.status;
    return st === 'OPEN' || st === 'SEEN' || st === 'ESCALATED';
  });

  const delayMin = effectiveRisk.inboundDelayMinutes ?? 0;
  const bufferMin = effectiveRisk.projectedBufferMinutes ?? baselineRisk.projectedBufferMinutes;
  const walkMin = effectiveRisk.requiredTransferMinutes || baselineRisk.requiredTransferMinutes;

  // Proportional train progress along leg 1 (slows down cleanly under delay)
  const progress = Math.min(0.86, Math.max(0.24, 0.72 - Math.min(delayMin, 40) / 100));

  const arrivalTimeDisplay = formatUtcHhMm(
    effectiveRisk.projectedArrivalA1 || leg1?.scheduledArrival || baselineRisk.projectedArrivalA1
  );
  const depTargetTimeDisplay = formatUtcHhMm(
    leg2?.scheduledDeparture || leg1?.scheduledArrival || baselineRisk.projectedDepartureD2
  );

  return (
    <div className="ct-stack-md">
      <header className="ct-card-head">
        <div className="ct-row-wrap">
          <h1 className="ct-title-lg">{t.journey.liveCockpit}</h1>
          <span className="ct-mono-sm ct-muted">
            {leg1?.trainNo}
            {leg2 ? ` → ${leg2.trainNo}` : ''}
          </span>
          <span className="ct-mono-sm ct-muted">
            · {leg1Km + leg2Km} km
          </span>
        </div>
        {journey.status === 'RECOVERING' && (
          <span className="ct-pill ct-pill-terracotta">
            {t.journey.recoveringBadge}
          </span>
        )}
      </header>

      {/* Tier-1 Warning Banner when survival < 60% */}
      {effectiveRisk.survivalPercentage < 60 && (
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

      {/* Cockpit Grid: Real Geographic Map (7 cols) + Connection Intelligence (5 cols) */}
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
              {hasLiveOrSimTelemetry && effectiveRisk.evaluatedAt
                ? `${effectiveRisk.evaluatedAt.slice(11, 16)} UTC`
                : t.journey.awaitingTelemetry}
            </span>
          </div>

          <CorridorLeafletMap
            journey={journey}
            risk={effectiveRisk}
            statusColor={vis.stroke}
            progress={progress}
            delayMinutes={delayMin}
          />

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
              <span className="ct-mono-sm">{effectiveRisk.recommendation}</span>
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
                {arrivalTimeDisplay} UTC
                {delayMin > 0 ? ` (+${delayMin.toFixed(0)}m)` : ''}
              </span>
            </div>
            <div className="ct-metric-tile">
              <span className="ct-label-sm ct-muted">
                {leg2 ? `${leg2.trainNo} ${t.journey.dep}` : t.journey.arrivalTarget}
              </span>
              <span className="ct-mono-md">{depTargetTimeDisplay} UTC</span>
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
