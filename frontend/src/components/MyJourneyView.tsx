import React, { useMemo } from 'react';
import { formatUtcHhMm, haversineKm } from '../data/stationsGeo';
import type { Translations } from '../i18n';
import type { AlertItem, FreshnessTier, Journey, JourneyRisk } from '../types';
import { CorridorLeafletMap } from './CorridorLeafletMap';

function buildBellCurvePaths(risk: JourneyRisk): {
  curveD: string;
  surviveAreaD: string;
  missAreaD: string;
  meanX: number;
  meanY: number;
  cutoffX: number;
} {
  const minX = 24;
  const maxX = 396;
  const baseY = 70;
  const peakH = 52;
  const cutoffX = 270;
  const sigmaX = 36;
  const bufferMin = Number.isFinite(risk.projectedBufferMinutes)
    ? risk.projectedBufferMinutes
    : 0;
  const meanX = Math.max(76, Math.min(346, cutoffX - bufferMin * 2.2));

  const pdfY = (x: number): number => {
    const z = (x - meanX) / sigmaX;
    return baseY - peakH * Math.exp(-0.5 * z * z);
  };

  const fullPts: [number, number][] = [];
  const steps = 48;
  for (let i = 0; i <= steps; i += 1) {
    const x = minX + ((maxX - minX) * i) / steps;
    fullPts.push([Number(x.toFixed(1)), Number(pdfY(x).toFixed(1))]);
  }

  const curveD = fullPts
    .map(([x, y], idx) => `${idx === 0 ? 'M' : 'L'} ${x} ${y}`)
    .join(' ');

  const cutoffY = Number(pdfY(cutoffX).toFixed(1));
  const leftPts = fullPts.filter(([x]) => x < cutoffX);
  const surviveAreaD = [
    `M ${minX} ${baseY}`,
    ...leftPts.map(([x, y]) => `L ${x} ${y}`),
    `L ${cutoffX} ${cutoffY}`,
    `L ${cutoffX} ${baseY} Z`,
  ].join(' ');

  const rightPts = fullPts.filter(([x]) => x > cutoffX);
  const missAreaD = [
    `M ${cutoffX} ${baseY}`,
    `L ${cutoffX} ${cutoffY}`,
    ...rightPts.map(([x, y]) => `L ${x} ${y}`),
    `L ${maxX} ${baseY} Z`,
  ].join(' ');

  return {
    curveD,
    surviveAreaD,
    missAreaD,
    meanX: Number(meanX.toFixed(1)),
    meanY: Number(pdfY(meanX).toFixed(1)),
    cutoffX,
  };
}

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
  pctText: string;
  barPct: number;
  label: string;
  stroke: string;
  badgeCls: string;
  numberCls: string;
} {
  if (!risk) {
    return {
      pctText: '—',
      barPct: 0,
      label: 'AWAITING LIVE TELEMETRY',
      stroke: '#5E5B54',
      badgeCls: 'ct-pill-neutral',
      numberCls: 'ct-muted',
    };
  }
  const pct = Math.round(risk.survivalPercentage);
  const level = risk.overallRiskLevel;
  if (level === 'MISSED' || level === 'CRITICAL' || level === 'HIGH_RISK' || pct < 60) {
    return {
      pctText: `${pct}%`,
      barPct: Math.min(100, Math.max(4, pct)),
      label: level.replace(/_/g, ' '),
      stroke: '#B53636',
      badgeCls: 'ct-pill-error',
      numberCls: 'ct-crimson',
    };
  }
  if (level === 'CAUTION' || pct < 85) {
    return {
      pctText: `${pct}%`,
      barPct: Math.min(100, Math.max(4, pct)),
      label: 'CAUTION',
      stroke: '#9A5B13',
      badgeCls: 'ct-pill-warning',
      numberCls: 'ct-amber',
    };
  }
  return {
    pctText: `${pct}%`,
    barPct: Math.min(100, Math.max(4, pct)),
    label: 'ON TRACK',
    stroke: '#236B4E',
    badgeCls: 'ct-pill-success',
    numberCls: 'ct-green',
  };
}

function isSimulatedRisk(risk: JourneyRisk | null): boolean {
  if (!risk) return false;
  return Boolean(
    risk.isSimulated ||
      risk.telemetrySource === 'SIM' ||
      risk.correlationId?.startsWith('sim-')
  );
}

function getFreshnessVisuals(risk: JourneyRisk | null): {
  text: string;
  cls: string;
  dotColor: string;
  modeLabel: string;
} {
  if (!risk) {
    return {
      text: 'AWAITING TELEMETRY',
      cls: 'ct-pill-neutral',
      dotColor: '#5E5B54',
      modeLabel: 'NO TELEMETRY YET',
    };
  }

  const simulated = isSimulatedRisk(risk);
  const tier: FreshnessTier | undefined = risk.freshnessTier;
  if (simulated) {
    return {
      text: tier === 'BLACKOUT' ? 'SIMULATED · BLACKOUT' : 'SIMULATED · DEMO',
      cls: tier === 'BLACKOUT' ? 'ct-pill-error' : 'ct-pill-warning',
      dotColor: tier === 'BLACKOUT' ? '#B53636' : '#9A5B13',
      modeLabel: 'SIMULATED TELEMETRY',
    };
  }

  const rawSource = (risk.telemetrySource || '').toUpperCase();
  const hasRealSource =
    risk.hasLiveTelemetry !== false &&
    Boolean(rawSource) &&
    rawSource !== 'UNKNOWN' &&
    rawSource !== 'SCHEDULE_ONLY';

  if (!hasRealSource) {
    return {
      text: 'SCHEDULED · NO LIVE PING',
      cls: 'ct-pill-warning',
      dotColor: '#9A5B13',
      modeLabel: 'SCHEDULE BASELINE ONLY',
    };
  }

  const sourceTag = rawSource;

  switch (tier) {
    case 'BLACKOUT':
      return {
        text: `${sourceTag} · BLACKOUT (>15M)`,
        cls: 'ct-pill-error',
        dotColor: '#B53636',
        modeLabel: `${sourceTag} BLACKOUT`,
      };
    case 'SLIGHTLY_STALE':
      return {
        text: `SLIGHTLY STALE · ${sourceTag}`,
        cls: 'ct-pill-warning',
        dotColor: '#9A5B13',
        modeLabel: `RECENT · ${sourceTag}`,
      };
    case 'ESTIMATED':
      return {
        text: `ESTIMATED · ${sourceTag}`,
        cls: 'ct-pill-warning',
        dotColor: '#9A5B13',
        modeLabel: `ESTIMATED · ${sourceTag}`,
      };
    case 'FRESH':
    default:
      return {
        text: `LIVE · ${sourceTag}`,
        cls: 'ct-pill-success',
        dotColor: '#236B4E',
        modeLabel: `LIVE · ${sourceTag}`,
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
  const bellCurve = useMemo(() => (risk ? buildBellCurvePaths(risk) : null), [risk]);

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
  const freshness = getFreshnessVisuals(risk);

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

  const delayMin = risk?.inboundDelayMinutes ?? 0;
  const progress = risk
    ? Math.min(0.86, Math.max(0.24, 0.72 - Math.min(delayMin, 40) / 100))
    : 0.5;

  const estArrText = risk?.projectedArrivalA1
    ? `${formatUtcHhMm(risk.projectedArrivalA1)} UTC${delayMin > 0 ? ` (+${delayMin.toFixed(0)}m)` : ''}`
    : '—';

  const depTargetText = risk?.projectedDepartureD2
    ? `${formatUtcHhMm(risk.projectedDepartureD2)} UTC`
    : '—';

  const walkText =
    risk && risk.requiredTransferMinutes !== undefined
      ? `${risk.requiredTransferMinutes.toFixed(0)} min${
          risk.transferWalkSource === 'DEFAULT_FALLBACK' ? ' (default)' : ''
        }`
      : '—';

  const bufferVal = risk?.projectedBufferMinutes;
  const bufferText =
    bufferVal !== undefined
      ? `${bufferVal >= 0 ? `+${bufferVal.toFixed(0)}` : bufferVal.toFixed(0)} min`
      : '—';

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
        <div className="ct-row-wrap">
          {journey.status === 'RECOVERING' && (
            <span className="ct-pill ct-pill-terracotta">
              {t.journey.recoveringBadge}
            </span>
          )}
          <button
            type="button"
            className="ct-btn ct-btn-secondary ct-btn-sm"
            onClick={onGoHome}
          >
            New Journey
          </button>
        </div>
      </header>

      {/* Tier-1 Warning Banner only when real AWS risk < 60% */}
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
                {vis.pctText}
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
              {risk?.evaluatedAt
                ? `${risk.evaluatedAt.slice(11, 19)} UTC`
                : t.journey.awaitingTelemetry}
            </span>
          </div>

          <CorridorLeafletMap
            journey={journey}
            risk={risk}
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
              {!risk
                ? 'Awaiting telemetry'
                : delayMin > 0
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
            <span className={`ct-display-lg ct-mono ${vis.numberCls}`}>{vis.pctText}</span>
            <span className={`ct-pill ${vis.badgeCls}`}>{vis.label}</span>
          </div>

          {risk && bellCurve ? (
            <div className="ct-surface-box ct-stack-xs">
              <div className="ct-card-head">
                <span className="ct-label-md ct-muted">
                  P(A1 + Tmin &le; D2)
                </span>
                <span className="ct-mono-sm">{risk.recommendation}</span>
              </div>
              <svg
                viewBox="0 0 420 92"
                className="ct-svg-block"
                role="img"
                aria-label={`Arrival survival probability curve: ${vis.pctText}`}
              >
                <line x1="20" y1="70" x2="400" y2="70" stroke="#DEDAD0" strokeWidth="1" />
                <path d={bellCurve.surviveAreaD} fill="#236B4E" fillOpacity="0.18" />
                <path d={bellCurve.missAreaD} fill="#B53636" fillOpacity="0.22" />
                <path
                  d={bellCurve.curveD}
                  fill="none"
                  stroke="#191918"
                  strokeWidth="2"
                />
                <line
                  x1={bellCurve.cutoffX}
                  y1="8"
                  x2={bellCurve.cutoffX}
                  y2="70"
                  stroke="#9A5B13"
                  strokeWidth="1.5"
                  strokeDasharray="4 3"
                />
                <circle
                  cx={bellCurve.meanX}
                  cy={bellCurve.meanY}
                  r="4"
                  fill={vis.stroke}
                />
                <text
                  x={bellCurve.meanX}
                  y="86"
                  textAnchor="middle"
                  className="ct-svg-mono"
                >
                  Exp {formatUtcHhMm(risk.projectedArrivalA1)}
                </text>
                <text
                  x={bellCurve.cutoffX + 6}
                  y="15"
                  textAnchor="start"
                  className="ct-svg-mono-amber"
                >
                  {risk.projectedDepartureD2
                    ? `Cutoff ${formatUtcHhMm(risk.projectedDepartureD2)}`
                    : 'Target'}
                </text>
              </svg>
              <div className="ct-progress-track">
                <div
                  className="ct-progress-fill"
                  style={{
                    width: `${vis.barPct}%`,
                    backgroundColor: vis.stroke,
                  }}
                />
              </div>
            </div>
          ) : (
            <div className="ct-surface-box ct-stack-xs">
              <div className="ct-card-head">
                <span className="ct-label-md ct-muted">{t.journey.connectionMargin}</span>
                <span className="ct-mono-sm ct-muted">AWAITING TELEMETRY</span>
              </div>
              <p className="ct-label-md ct-muted">
                Arrival distribution curve and connection probability appear once live telemetry or simulation results arrive from AWS.
              </p>
            </div>
          )}

          <div className="ct-metrics-2">
            <div className="ct-metric-tile">
              <span className="ct-label-sm ct-muted">
                {leg1?.trainNo} {t.journey.estArr}
              </span>
              <span className="ct-mono-md">{estArrText}</span>
            </div>
            <div className="ct-metric-tile">
              <span className="ct-label-sm ct-muted">
                {leg2 ? `${leg2.trainNo} ${t.journey.dep}` : t.journey.arrivalTarget}
              </span>
              <span className="ct-mono-md">{depTargetText}</span>
            </div>
            <div className="ct-metric-tile">
              <span className="ct-label-sm ct-muted">{t.journey.transferWalk}</span>
              <span className="ct-mono-md">{walkText}</span>
            </div>
            <div className="ct-metric-tile">
              <span className="ct-label-sm ct-muted">{t.journey.netBuffer}</span>
              <span
                className={`ct-mono-md ${
                  bufferVal === undefined
                    ? 'ct-muted'
                    : bufferVal < 0
                      ? 'ct-crimson'
                      : 'ct-green'
                }`}
              >
                {bufferText}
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
          className={`ct-module-card ${
            risk && risk.survivalPercentage < 60 ? 'ct-module-alert' : ''
          }`}
          onClick={onOpenPlanB}
        >
          <div className="ct-card-head">
            <span className="ct-title-md">{t.journey.planB}</span>
            <span
              className={`ct-mono-sm ${
                risk && risk.survivalPercentage < 60 ? 'ct-crimson' : 'ct-terracotta'
              }`}
            >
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
