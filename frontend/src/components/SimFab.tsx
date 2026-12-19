import React, { useState } from 'react';
import type { SimulatorScenario } from '../types';

interface SimFabProps {
  hasJourney: boolean;
  runningScenario: SimulatorScenario | null;
  onRunScenario: (scenario: SimulatorScenario) => void;
}

const SCENARIOS: { id: SimulatorScenario; label: string }[] = [
  { id: 'NORMAL', label: 'Normal Run' },
  { id: 'DENSE_FOG', label: 'Dense Fog' },
  { id: 'CONGESTION', label: 'Corridor Congestion' },
  { id: 'UNSCHEDULED_HALT', label: 'Unscheduled Halt' },
  { id: 'API_BLACKOUT', label: 'Feed Blackout (GPS)' },
  { id: 'RECOVERY', label: 'Blackout Recovery' },
];

export const SimFab: React.FC<SimFabProps> = ({
  hasJourney,
  runningScenario,
  onRunScenario,
}) => {
  const [open, setOpen] = useState(false);

  return (
    <div className="sim-fab-wrap">
      {open && (
        <div className="sim-popover" role="dialog" aria-label="Telemetry Simulator">
          <div className="sim-popover-head">
            <span className="eyebrow">DEMO SIMULATOR</span>
            <button
              type="button"
              className="btn-icon"
              onClick={() => setOpen(false)}
              aria-label="Close simulator"
            >
              ✕
            </button>
          </div>
          {!hasJourney ? (
            <div className="sim-empty">Start a journey first.</div>
          ) : (
            <div className="sim-list">
              {SCENARIOS.map((sc) => (
                <button
                  key={sc.id}
                  type="button"
                  className="sim-item-btn"
                  disabled={runningScenario !== null}
                  onClick={() => {
                    onRunScenario(sc.id);
                    setOpen(false);
                  }}
                >
                  {runningScenario === sc.id ? 'Running...' : sc.label}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      <button
        type="button"
        className="sim-fab"
        onClick={() => setOpen((v) => !v)}
        title="Open telemetry simulator"
      >
        {runningScenario ? '...' : 'Sim'}
      </button>
    </div>
  );
};
