import React, { useEffect, useState } from 'react';
import { getStationLayout } from '../api';
import type { StationLayoutResponse } from '../types';

export const StationAssistView: React.FC = () => {
  const [stationCode, setStationCode] = useState<'BZA' | 'SC'>('SC');
  const [fromPlatform, setFromPlatform] = useState('1');
  const [toPlatform, setToPlatform] = useState('8');
  const [stepFree, setStepFree] = useState(true);
  const [data, setData] = useState<StationLayoutResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
  }, [stationCode, fromPlatform, toPlatform, stepFree]);

  const platforms = data?.layout.platforms ?? [
    { platformNumber: '1', accessible: true, amenities: [] },
    { platformNumber: '4', accessible: true, amenities: [] },
    { platformNumber: '8', accessible: true, amenities: [] },
  ];

  const route = data?.recommendedTransfer;

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <span className="eyebrow">STATION TRANSFER ASSIST</span>
          <h3 className="card-title">Indoor Platform Routing</h3>
        </div>
        <div className="segmented-mini">
          {(['BZA', 'SC'] as const).map((code) => (
            <button
              key={code}
              type="button"
              className={`mini-btn ${stationCode === code ? 'active' : ''}`}
              onClick={() => setStationCode(code)}
            >
              {code}
            </button>
          ))}
        </div>
      </div>

      <div className="form-grid">
        <label className="field">
          <span>FROM PLATFORM</span>
          <select
            value={fromPlatform}
            onChange={(e) => setFromPlatform(e.target.value)}
          >
            {platforms.map((p) => (
              <option key={p.platformNumber} value={p.platformNumber}>
                Platform {p.platformNumber}
              </option>
            ))}
          </select>
        </label>

        <label className="field">
          <span>TO PLATFORM</span>
          <select
            value={toPlatform}
            onChange={(e) => setToPlatform(e.target.value)}
          >
            {platforms.map((p) => (
              <option key={p.platformNumber} value={p.platformNumber}>
                Platform {p.platformNumber}
              </option>
            ))}
          </select>
        </label>
      </div>

      <label className="toggle-row">
        <input
          type="checkbox"
          checked={stepFree}
          onChange={(e) => setStepFree(e.target.checked)}
        />
        <span>Prefer step-free lifts &amp; ramps</span>
      </label>

      {loading && <div className="empty-state">Calculating transfer route...</div>}
      {error && <div className="error-banner">{error}</div>}

      {route && !loading && (
        <div className="route-result">
          <div className="route-stats">
            <div className="metric-box">
              <span className="metric-label">DISTANCE</span>
              <span className="metric-value mono">
                {route.distanceMeters.toFixed(0)} m
              </span>
            </div>
            <div className="metric-box">
              <span className="metric-label">WALK TIME</span>
              <span className="metric-value mono">
                {route.estimatedWalkMinutes.toFixed(1)} min
              </span>
            </div>
            <div className="metric-box">
              <span className="metric-label">ACCESS</span>
              <span className="metric-value metric-sm">
                {route.stepFree ? 'Step-Free' : 'Stairs (FOB)'}
              </span>
            </div>
          </div>

          <ol className="step-list">
            {route.instructions.map((instr, idx) => (
              <li key={idx}>{instr}</li>
            ))}
          </ol>
        </div>
      )}
    </div>
  );
};
