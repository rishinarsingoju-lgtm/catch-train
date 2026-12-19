import React from 'react';
import type { FreshnessTier, Journey, JourneyRisk } from '../types';
import { statusColorHex } from './CorridorMap';

interface CatchProbabilityCardProps {
  journey: Journey;
  risk: JourneyRisk | null;
  onOpenPlanB: () => void;
  onOpenShare: () => void;
}

function freshnessLabel(tier?: FreshnessTier): { text: string; cls: string } {
  switch (tier) {
    case 'FRESH':
      return { text: 'FRESH ≤2M', cls: 'badge-green' };
    case 'SLIGHTLY_STALE':
      return { text: 'SLIGHTLY STALE', cls: 'badge-amber' };
    case 'ESTIMATED':
      return { text: 'ESTIMATED', cls: 'badge-amber' };
    case 'BLACKOUT':
      return { text: 'BLACKOUT >15M', cls: 'badge-red' };
    default:
      return { text: 'SCHEDULED', cls: 'badge-muted' };
  }
}

function riskBadgeClass(level?: string): string {
  switch (level) {
    case 'ON_TRACK':
      return 'badge-green';
    case 'CAUTION':
      return 'badge-amber';
    case 'HIGH_RISK':
    case 'CRITICAL':
    case 'MISSED':
      return 'badge-red';
    default:
      return 'badge-green';
  }
}

export const CatchProbabilityCard: React.FC<CatchProbabilityCardProps> = ({
  journey,
  risk,
  onOpenPlanB,
  onOpenShare,
}) => {
  const pct = risk ? Math.round(risk.survivalPercentage) : 96;
  const level = risk?.overallRiskLevel ?? 'ON_TRACK';
  const bufferMin = risk ? risk.projectedBufferMinutes : 16;
  const transferMin = risk ? risk.requiredTransferMinutes : 10;
  const color = statusColorHex(risk);
  const freshness = freshnessLabel(risk?.freshnessTier);

  return (
    <div className="card">
      <div className="prob-header">
        <div>
          <span className="eyebrow">CATCH PROBABILITY</span>
          <div className="prob-number mono" style={{ color }}>
            {pct}%
          </div>
        </div>
        <div className="prob-badges">
          <span className={`badge ${riskBadgeClass(level)}`}>{level}</span>
          <span className={`badge ${freshness.cls}`}>{freshness.text}</span>
          {journey.status === 'RECOVERING' && (
            <span className="badge badge-dark">RECOVERING</span>
          )}
        </div>
      </div>

      {/* Crisp timetable bar */}
      <div className="prob-bar-track" aria-hidden="true">
        <div
          className="prob-bar-fill"
          style={{
            width: `${Math.min(100, Math.max(4, pct))}%`,
            backgroundColor: color,
          }}
        />
      </div>

      <div className="metrics-grid">
        <div className="metric-box">
          <span className="metric-label">PROJECTED BUFFER</span>
          <span
            className="metric-value mono"
            style={{ color: bufferMin < 0 ? '#B91C1C' : '#111315' }}
          >
            {bufferMin >= 0 ? `+${bufferMin.toFixed(1)}` : bufferMin.toFixed(1)} min
          </span>
        </div>
        <div className="metric-box">
          <span className="metric-label">MIN TRANSFER</span>
          <span className="metric-value mono">{transferMin.toFixed(0)} min</span>
        </div>
        <div className="metric-box">
          <span className="metric-label">RECOMMENDATION</span>
          <span className="metric-value metric-sm">
            {risk?.recommendation ?? 'PROCEED'}
          </span>
        </div>
        <div className="metric-box">
          <span className="metric-label">JOURNEY STATUS</span>
          <span className="metric-value metric-sm">{journey.status}</span>
        </div>
      </div>

      <div className="action-row">
        <button className="btn btn-primary" onClick={onOpenPlanB}>
          Plan B Options
        </button>
        <button className="btn btn-secondary" onClick={onOpenShare}>
          Share Circle
        </button>
      </div>
    </div>
  );
};
