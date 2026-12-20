import React, { useEffect, useMemo, useState } from 'react';
import { getStationLayout } from '../api';
import type { Translations } from '../i18n';
import type { StationLayoutResponse } from '../types';

interface StationAssistModalProps {
  t: Translations;
  open: boolean;
  initialStationCode?: 'BZA' | 'SC';
  onClose: () => void;
}

export const StationAssistModal: React.FC<StationAssistModalProps> = ({
  t,
  open,
  initialStationCode = 'BZA',
  onClose,
}) => {
  const [stationCode, setStationCode] = useState<'BZA' | 'SC'>(initialStationCode);
  const [fromPlatform, setFromPlatform] = useState('1');
  const [toPlatform, setToPlatform] = useState(
    initialStationCode === 'BZA' ? '6' : '8'
  );
  const [stepFree, setStepFree] = useState(true);
  const [data, setData] = useState<StationLayoutResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setStationCode(initialStationCode);
    }
  }, [open, initialStationCode]);

  useEffect(() => {
    if (stationCode === 'BZA') {
      setFromPlatform('1');
      setToPlatform('6');
    } else {
      setFromPlatform('1');
      setToPlatform('8');
    }
  }, [stationCode]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true);
    setError(null);
    getStationLayout(stationCode, fromPlatform, toPlatform, stepFree)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err: Error) => {
        if (active) setError(err.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, stationCode, fromPlatform, toPlatform, stepFree]);

  const platforms = useMemo(
    () =>
      data?.layout.platforms ?? [
        { platformNumber: '1', accessible: true, amenities: [] },
        { platformNumber: '4', accessible: true, amenities: [] },
        { platformNumber: '6', accessible: true, amenities: [] },
      ],
    [data]
  );

  const route = data?.recommendedTransfer;

  // Map platform rows & vertical corridors cleanly inside SVG (660 x 300)
  const mapGeometry = useMemo(() => {
    const svgW = 660;
    const topPad = 32;
    const rowHeight = 36;
    const rowGap = 12;

    const platformRows = platforms.map((p, idx) => {
      const y = topPad + idx * (rowHeight + rowGap);
      return {
        platformNumber: p.platformNumber,
        nodeId: `PF-${p.platformNumber}`,
        y,
        midY: y + rowHeight / 2,
        height: rowHeight,
        isOrigin: p.platformNumber === fromPlatform,
        isTarget: p.platformNumber === toPlatform,
      };
    });

    const lastBottom =
      platformRows.length > 0
        ? platformRows[platformRows.length - 1].y + rowHeight
        : 210;
    const svgH = Math.max(260, lastBottom + 56);

    const fobX = 210;
    const stepFreeX = 435;
    const originX = 120;
    const targetX = 540;

    const originRow = platformRows.find((r) => r.isOrigin);
    const targetRow = platformRows.find((r) => r.isTarget);

    // Determine corridor X from Dijkstra pathNodes
    const usesFob = Boolean(
      route?.pathNodes.some((n) => n.includes('FOB'))
    );
    const corridorX = usesFob ? fobX : stepFreeX;

    let pathD = '';
    if (originRow && targetRow) {
      if (originRow.nodeId === targetRow.nodeId) {
        pathD = `M ${originX} ${originRow.midY} L ${targetX} ${targetRow.midY}`;
      } else {
        pathD = `M ${originX} ${originRow.midY} L ${corridorX} ${originRow.midY} L ${corridorX} ${targetRow.midY} L ${targetX} ${targetRow.midY}`;
      }
    }

    return {
      svgW,
      svgH,
      topPad,
      lastBottom,
      platformRows,
      fobX,
      stepFreeX,
      corridorX,
      originX,
      targetX,
      originRow,
      targetRow,
      usesFob,
      pathD,
    };
  }, [platforms, fromPlatform, toPlatform, route]);

  if (!open) return null;

  const fobLabel = stationCode === 'BZA' ? 'CENTRAL FOB' : 'EAST FOB';
  const accessibleLabel =
    stationCode === 'BZA' ? 'SOUTH SUBWAY · LIFTS' : 'SKYWALK · LIFTS';

  return (
    <div
      className="ct-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Station Assist Indoor Map"
    >
      <div className="ct-modal-panel ct-modal-wide ct-stack-md">
        <header className="ct-card-head">
          <div className="ct-stack-xs">
            <span className="ct-label-sm ct-muted">{t.station.eyebrow}</span>
            <h2 className="ct-title-lg">
              {t.station.titlePrefix} · {stationCode} ({data?.layout.stationName || stationCode})
            </h2>
          </div>

          <div className="ct-row-wrap">
            <div className="ct-segmented">
              {(['BZA', 'SC'] as const).map((code) => (
                <button
                  key={code}
                  type="button"
                  className={`ct-seg-btn ${stationCode === code ? 'active' : ''}`}
                  onClick={() => setStationCode(code)}
                >
                  {code}
                </button>
              ))}
            </div>
            <button
              type="button"
              className="ct-btn ct-btn-secondary ct-btn-sm"
              onClick={onClose}
            >
              {t.nav.close}
            </button>
          </div>
        </header>

        <div className="ct-form-grid-3">
          <label className="ct-field">
            <span className="ct-label">{t.station.fromPlatform}</span>
            <select
              value={fromPlatform}
              onChange={(e) => setFromPlatform(e.target.value)}
            >
              {platforms.map((p) => (
                <option key={p.platformNumber} value={p.platformNumber}>
                  PF {p.platformNumber}
                </option>
              ))}
            </select>
          </label>

          <label className="ct-field">
            <span className="ct-label">{t.station.toPlatform}</span>
            <select
              value={toPlatform}
              onChange={(e) => setToPlatform(e.target.value)}
            >
              {platforms.map((p) => (
                <option key={p.platformNumber} value={p.platformNumber}>
                  PF {p.platformNumber}
                </option>
              ))}
            </select>
          </label>

          <label className="ct-toggle-pill">
            <input
              type="checkbox"
              checked={stepFree}
              onChange={(e) => setStepFree(e.target.checked)}
            />
            <span>{t.station.stepFree}</span>
          </label>
        </div>

        {/* Map-First 2-Column Layout matching Stitch station_assist_bza_map_web */}
        <div className="ct-station-grid">
          <div className="ct-card ct-stack-xs">
            <div className="ct-card-head">
              <span className="ct-mono-sm ct-terracotta">
                {stationCode} {t.station.concourseHeading}
              </span>
              <span className="ct-mono-sm ct-muted">
                {route
                  ? `${route.distanceMeters.toFixed(0)}m · ${route.estimatedWalkMinutes.toFixed(1)} min`
                  : 'Select platforms'}
              </span>
            </div>

            <div className="ct-map-frame">
              <svg
                viewBox={`0 0 ${mapGeometry.svgW} ${mapGeometry.svgH}`}
                className="ct-svg-block"
                role="img"
                aria-label={`Interactive indoor map for ${stationCode} from Platform ${fromPlatform} to Platform ${toPlatform}`}
              >
                <defs>
                  <pattern
                    id="ct-station-grid"
                    width="24"
                    height="24"
                    patternUnits="userSpaceOnUse"
                  >
                    <path
                      d="M 24 0 L 0 0 0 24"
                      fill="none"
                      stroke="#EAE6DC"
                      strokeWidth="1"
                    />
                  </pattern>
                </defs>
                <rect
                  width={mapGeometry.svgW}
                  height={mapGeometry.svgH}
                  fill="#FAF9F5"
                />
                <rect
                  width={mapGeometry.svgW}
                  height={mapGeometry.svgH}
                  fill="url(#ct-station-grid)"
                />

                {/* Platform Tracks */}
                {mapGeometry.platformRows.map((row) => {
                  const fill = row.isTarget
                    ? '#E4F2EC'
                    : row.isOrigin
                      ? '#FFFFFF'
                      : '#F2EFE9';
                  const stroke = row.isTarget
                    ? '#236B4E'
                    : row.isOrigin
                      ? '#B85D3B'
                      : '#DEDAD0';
                  const strokeWidth = row.isTarget || row.isOrigin ? 2 : 1;

                  return (
                    <g key={row.nodeId}>
                      <rect
                        x="28"
                        y={row.y}
                        width="604"
                        height={row.height}
                        rx="4"
                        fill={fill}
                        stroke={stroke}
                        strokeWidth={strokeWidth}
                      />
                      <text
                        x="42"
                        y={row.y + 22}
                        className={
                          row.isTarget ? 'ct-svg-stn-green' : 'ct-svg-stn'
                        }
                      >
                        PF {row.platformNumber}
                        {row.isOrigin ? ' · ARRIVAL' : ''}
                        {row.isTarget ? ' · TARGET' : ''}
                      </text>
                    </g>
                  );
                })}

                {/* FOB Stairs Corridor */}
                <rect
                  x={mapGeometry.fobX - 24}
                  y={mapGeometry.topPad - 12}
                  width="48"
                  height={mapGeometry.lastBottom - mapGeometry.topPad + 24}
                  rx="4"
                  fill={mapGeometry.usesFob ? '#EAE6DC' : '#F2EFE9'}
                  fillOpacity="0.92"
                  stroke={mapGeometry.usesFob ? '#262624' : '#DEDAD0'}
                  strokeWidth={mapGeometry.usesFob ? 1.5 : 1}
                />
                <text
                  x={mapGeometry.fobX}
                  y={mapGeometry.lastBottom + 32}
                  textAnchor="middle"
                  className="ct-svg-mono"
                >
                  {fobLabel}
                </text>

                {/* Step-Free Subway / Skywalk + Lifts Corridor */}
                <rect
                  x={mapGeometry.stepFreeX - 28}
                  y={mapGeometry.topPad - 12}
                  width="56"
                  height={mapGeometry.lastBottom - mapGeometry.topPad + 24}
                  rx="4"
                  fill={!mapGeometry.usesFob ? '#EAE6DC' : '#F2EFE9'}
                  fillOpacity="0.92"
                  stroke={!mapGeometry.usesFob ? '#236B4E' : '#DEDAD0'}
                  strokeWidth={!mapGeometry.usesFob ? 1.5 : 1}
                />
                <text
                  x={mapGeometry.stepFreeX}
                  y={mapGeometry.lastBottom + 32}
                  textAnchor="middle"
                  className="ct-svg-mono"
                >
                  {accessibleLabel}
                </text>

                {/* Elevator / Lift nodes on origin & target platforms when step-free */}
                {!mapGeometry.usesFob && mapGeometry.originRow && (
                  <circle
                    cx={mapGeometry.stepFreeX}
                    cy={mapGeometry.originRow.midY}
                    r="5"
                    fill="#FFFFFF"
                    stroke="#236B4E"
                    strokeWidth="2"
                  />
                )}
                {!mapGeometry.usesFob && mapGeometry.targetRow && (
                  <circle
                    cx={mapGeometry.stepFreeX}
                    cy={mapGeometry.targetRow.midY}
                    r="5"
                    fill="#FFFFFF"
                    stroke="#236B4E"
                    strokeWidth="2"
                  />
                )}

                {/* Dijkstra Walking Route */}
                {mapGeometry.pathD && (
                  <path
                    d={mapGeometry.pathD}
                    fill="none"
                    stroke="#236B4E"
                    strokeWidth="3.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                )}

                {/* Origin Marker */}
                {mapGeometry.originRow && (
                  <g>
                    <circle
                      cx={mapGeometry.originX}
                      cy={mapGeometry.originRow.midY}
                      r="7"
                      fill="#B85D3B"
                      stroke="#FFFFFF"
                      strokeWidth="2"
                    />
                    <text
                      x={mapGeometry.originX}
                      y={mapGeometry.originRow.y - 5}
                      textAnchor="middle"
                      className="ct-svg-mono"
                    >
                      YOU (PF {fromPlatform})
                    </text>
                  </g>
                )}

                {/* Target Marker */}
                {mapGeometry.targetRow && (
                  <g>
                    <circle
                      cx={mapGeometry.targetX}
                      cy={mapGeometry.targetRow.midY}
                      r="7"
                      fill="#236B4E"
                      stroke="#FFFFFF"
                      strokeWidth="2"
                    />
                    <text
                      x={mapGeometry.targetX}
                      y={mapGeometry.targetRow.y - 5}
                      textAnchor="middle"
                      className="ct-svg-stn-green"
                    >
                      BOARD PF {toPlatform}
                    </text>
                  </g>
                )}
              </svg>
            </div>
          </div>

          {/* Right Column: Metrics & Turn-by-Turn Route */}
          <div className="ct-card ct-stack-sm">
            {loading && (
              <div className="ct-empty-panel">{t.station.calculating}</div>
            )}
            {error && <div className="ct-banner ct-banner-error">{error}</div>}

            {route && !loading && (
              <>
                <div className="ct-metrics-2">
                  <div className="ct-metric-tile">
                    <span className="ct-label-sm ct-muted">{t.station.distance}</span>
                    <span className="ct-mono-md">
                      {route.distanceMeters.toFixed(0)} m
                    </span>
                  </div>
                  <div className="ct-metric-tile">
                    <span className="ct-label-sm ct-muted">{t.station.estWalk}</span>
                    <span className="ct-mono-md">
                      {route.estimatedWalkMinutes.toFixed(1)} min
                    </span>
                  </div>
                  <div className="ct-metric-tile">
                    <span className="ct-label-sm ct-muted">{t.station.pace}</span>
                    <span className="ct-mono-md">{route.paceMps} m/s</span>
                  </div>
                  <div className="ct-metric-tile">
                    <span className="ct-label-sm ct-muted">{t.station.access}</span>
                    <span className="ct-mono-md ct-green">
                      {route.stepFree ? t.station.stepFreeVal : t.station.stairsVal}
                    </span>
                  </div>
                </div>

                <div className="ct-row-wrap">
                  {route.pathNodes.map((node, i) => (
                    <React.Fragment key={`${node}-${i}`}>
                      <span className="ct-pill ct-pill-neutral ct-mono">
                        {node}
                      </span>
                      {i < route.pathNodes.length - 1 && (
                        <span className="ct-muted">→</span>
                      )}
                    </React.Fragment>
                  ))}
                </div>

                <h3 className="ct-title-md">{t.station.turnByTurn}</h3>
                <ol className="ct-turn-list">
                  {route.instructions.map((instr, idx) => (
                    <li key={idx} className="ct-turn-item">
                      <span className="ct-mono-sm ct-terracotta">
                        {String(idx + 1).padStart(2, '0')}
                      </span>
                      <span className="ct-body-md">{instr}</span>
                    </li>
                  ))}
                </ol>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
