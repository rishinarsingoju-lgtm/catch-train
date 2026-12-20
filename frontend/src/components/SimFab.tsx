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
    <div className="ct-sim-fab-wrap">
      {open && (
        <div className="ct-sim-popover" role="dialog" aria-label="Simulator">
          <div className="ct-card-head">
            <span className="ct-mono-sm ct-muted">SIM</span>
            <button
              type="button"
              className="ct-link-btn"
              onClick={() => setOpen(false)}
            >
              Close
            </button>
          </div>
          {!hasJourney ? (
            <div className="ct-mono-sm ct-muted">Start a journey first.</div>
          ) : (
            <div className="ct-stack-xs">
              {SCENARIOS.map((sc) => (
                <button
                  key={sc.id}
                  type="button"
                  className="ct-sim-btn"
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
        className="ct-sim-fab"
        onClick={() => setOpen((v) => !v)}
        aria-label="Toggle simulation trigger"
      >
        {runningScenario ? '...' : 'Sim'}
      </button>
    </div>
  );
};
