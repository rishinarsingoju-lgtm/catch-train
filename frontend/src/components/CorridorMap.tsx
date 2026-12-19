import React from 'react';
import type { Journey, JourneyRisk } from '../types';

interface CorridorMapProps {
  journey: Journey;
  risk: JourneyRisk | null;
}

export function statusColorHex(risk: JourneyRisk | null): string {
  const pct = risk?.survivalPercentage ?? 96;
  if (risk?.overallRiskLevel === 'MISSED' || pct < 60) return '#B91C1C';
  if (pct < 85) return '#B45309';
  return '#0F7A4A';
}

export const CorridorMap: React.FC<CorridorMapProps> = ({ journey, risk }) => {
  const color = statusColorHex(risk);
  const delay = risk?.inboundDelayMinutes ?? 0;
  const fog = risk?.fogSeverity && risk.fogSeverity !== 'NONE' ? risk.fogSeverity : null;
  const isConnecting = journey.legs.length >= 2;

  const leg1 = journey.legs[0];
  const leg2 = journey.legs[1];
  const stn1 = leg1?.fromStationCode || journey.originStationCode;
  const stn2 = isConnecting
    ? leg1?.toStationCode || leg2?.fromStationCode || 'SC'
    : leg1?.toStationCode || journey.destinationStationCode;
  const stn3 = isConnecting ? leg2?.toStationCode || journey.destinationStationCode : null;

  const endX = isConnecting ? 200 : 312;
  const trainProgress = Math.min(0.88, Math.max(0.24, 0.72 - Math.min(delay, 35) / 100));
  const trainX = 48 + (endX - 48) * trainProgress;

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <span className="eyebrow">ROUTE PROGRESS</span>
          <h3 className="card-title mono">
            {isConnecting ? `${stn1} → ${stn2} → ${stn3}` : `${stn1} → ${stn2}`}
          </h3>
        </div>
        <div className="chip-row">
          {fog && <span className="badge badge-amber">FOG: {fog}</span>}
          <span className="badge badge-muted mono">
            {delay > 0 ? `+${delay.toFixed(0)}m` : 'ON TIME'}
          </span>
        </div>
      </div>

      <svg
        viewBox="0 0 360 116"
        className="corridor-svg"
        role="img"
        aria-label="Route corridor progress"
      >
        {/* Base timetable rail */}
        <line x1="48" y1="62" x2="312" y2="62" stroke="#E2E0D8" strokeWidth="4" />

        {/* Active Leg 1 */}
        <line x1="48" y1="62" x2={endX} y2="62" stroke={color} strokeWidth="4" />

        {/* Leg 2 dashed transfer segment */}
        {isConnecting && (
          <line
            x1="200"
            y1="62"
            x2="312"
            y2="62"
            stroke={color}
            strokeWidth="3"
            strokeDasharray="5 4"
          />
        )}

        {/* Origin Station */}
        <circle cx="48" cy="62" r="6" fill="#FFFFFF" stroke="#111315" strokeWidth="2.5" />
        <text x="48" y="88" textAnchor="middle" className="svg-stn">
          {stn1}
        </text>
        <text x="48" y="103" textAnchor="middle" className="svg-sub">
          {leg1?.trainNo}
        </text>

        {/* Middle / End Station */}
        {isConnecting ? (
          <>
            <circle cx="200" cy="62" r="7" fill="#FFFFFF" stroke={color} strokeWidth="3" />
            <text x="200" y="26" textAnchor="middle" className="svg-hub">
              TRANSFER
            </text>
            <text x="200" y="88" textAnchor="middle" className="svg-stn">
              {stn2}
            </text>
            <text x="200" y="103" textAnchor="middle" className="svg-sub">
              {risk ? `${risk.projectedBufferMinutes.toFixed(0)}m buf` : '26m sched'}
            </text>

            <circle cx="312" cy="62" r="6" fill="#FFFFFF" stroke="#666A6F" strokeWidth="2.5" />
            <text x="312" y="88" textAnchor="middle" className="svg-stn">
              {stn3}
            </text>
            <text x="312" y="103" textAnchor="middle" className="svg-sub">
              {leg2?.trainNo}
            </text>
          </>
        ) : (
          <>
            <circle cx="312" cy="62" r="6" fill="#FFFFFF" stroke="#111315" strokeWidth="2.5" />
            <text x="312" y="88" textAnchor="middle" className="svg-stn">
              {stn2}
            </text>
            <text x="312" y="103" textAnchor="middle" className="svg-sub">
              DEST
            </text>
          </>
        )}

        {/* Live train position marker */}
        <g transform={`translate(${trainX}, 62)`}>
          <circle r="11" fill={color} className="train-pulse" />
          <circle r="5.5" fill={color} stroke="#FFFFFF" strokeWidth="2" />
          <rect
            x="-20"
            y="-28"
            width="40"
            height="16"
            rx="3"
            fill="#111315"
          />
          <text x="0" y="-17" textAnchor="middle" className="svg-train-tag">
            {leg1?.trainNo}
          </text>
        </g>
      </svg>
    </div>
  );
};
