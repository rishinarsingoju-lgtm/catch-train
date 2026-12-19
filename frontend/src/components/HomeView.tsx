import React, { useState } from 'react';
import type { CreateJourneyPayload } from '../types';

interface HomeViewProps {
  submitting: boolean;
  onSubmitJourney: (payload: CreateJourneyPayload) => void;
}

const STATION_PRESETS: Record<string, string> = {
  BZA: 'Vijayawada Jn',
  SC: 'Secunderabad Jn',
  HYB: 'Hyderabad Deccan',
  VSKP: 'Visakhapatnam Jn',
  NDLS: 'New Delhi',
  CNB: 'Kanpur Central',
};

function parseStationCode(input: string): string {
  const token = input.split('·')[0].trim().toUpperCase();
  return token.replace(/[^A-Z0-9]/g, '').slice(0, 6);
}

function getTodayDateString(): string {
  return new Date().toISOString().slice(0, 10);
}

export const HomeView: React.FC<HomeViewProps> = ({
  submitting,
  onSubmitJourney,
}) => {
  const [mode, setMode] = useState<'single' | 'connecting'>('connecting');
  const [fromStation, setFromStation] = useState('');
  const [train1No, setTrain1No] = useState('');
  const [transferHub, setTransferHub] = useState('');
  const [train2No, setTrain2No] = useState('');
  const [toStation, setToStation] = useState('');
  const [serviceDate, setServiceDate] = useState(getTodayDateString);
  const [formError, setFormError] = useState<string | null>(null);

  const fromCode = parseStationCode(fromStation);
  const hubCode = parseStationCode(transferHub);
  const toCode = parseStationCode(toStation);
  const t1 = train1No.trim();
  const t2 = train2No.trim();

  const isFormComplete =
    Boolean(fromCode && t1 && toCode && serviceDate) &&
    (mode === 'single' || Boolean(hubCode && t2));

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);

    if (!isFormComplete) {
      setFormError('Complete all required fields before checking connection.');
      return;
    }

    if (mode === 'single') {
      if (fromCode === toCode) {
        setFormError('Origin and destination stations must differ.');
        return;
      }
      onSubmitJourney({
        title: `${fromCode} → ${toCode}`,
        passengerCount: 1,
        legs: [
          {
            legIndex: 1,
            trainNo: t1,
            serviceDate,
            fromStationCode: fromCode,
            toStationCode: toCode,
            scheduledDeparture: `${serviceDate}T05:00:00Z`,
            scheduledArrival: `${serviceDate}T09:00:00Z`,
            platform: '1',
          },
        ],
      });
      return;
    }

    if (fromCode === hubCode || hubCode === toCode || fromCode === toCode) {
      setFormError('Origin, transfer hub, and destination must be distinct stations.');
      return;
    }

    onSubmitJourney({
      title: `${fromCode} → ${hubCode} → ${toCode}`,
      passengerCount: 1,
      legs: [
        {
          legIndex: 1,
          trainNo: t1,
          serviceDate,
          fromStationCode: fromCode,
          toStationCode: hubCode,
          scheduledDeparture: `${serviceDate}T05:00:00Z`,
          scheduledArrival: `${serviceDate}T09:00:00Z`,
          platform: '1',
        },
        {
          legIndex: 2,
          trainNo: t2,
          serviceDate,
          fromStationCode: hubCode,
          toStationCode: toCode,
          scheduledDeparture: `${serviceDate}T09:26:00Z`,
          scheduledArrival: `${serviceDate}T10:10:00Z`,
          platform: '4',
        },
      ],
    });
  };

  return (
    <div className="stack">
      <div className="page-head">
        <span className="eyebrow">PRE-BOOKING RISK CHECK</span>
        <h1 className="page-title">Journey Connection Setup</h1>
      </div>

      <div className="segmented-tabs" role="tablist" aria-label="Journey type">
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'single'}
          className={`seg-tab ${mode === 'single' ? 'active' : ''}`}
          onClick={() => setMode('single')}
        >
          Single Train
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'connecting'}
          className={`seg-tab ${mode === 'connecting' ? 'active' : ''}`}
          onClick={() => setMode('connecting')}
        >
          Connecting
        </button>
      </div>

      <form onSubmit={handleSubmit} className="stack-tight">
        <div className="timetable-card">
          <label className="tt-field">
            <span className="tt-label">FROM STATION</span>
            <input
              type="text"
              list="station-codes"
              value={fromStation}
              onChange={(e) => setFromStation(e.target.value)}
              placeholder="Enter station code (e.g. NDLS)"
              required
            />
          </label>

          <label className="tt-field">
            <span className="tt-label">TRAIN 1 NO.</span>
            <input
              type="text"
              className="mono"
              value={train1No}
              onChange={(e) => setTrain1No(e.target.value)}
              placeholder="Train number"
              required
            />
          </label>

          {mode === 'connecting' && (
            <>
              <label className="tt-field">
                <span className="tt-label">TRANSFER HUB</span>
                <input
                  type="text"
                  list="station-codes"
                  value={transferHub}
                  onChange={(e) => setTransferHub(e.target.value)}
                  placeholder="Enter transfer station (e.g. CNB)"
                  required
                />
              </label>

              <label className="tt-field">
                <span className="tt-label">TRAIN 2 NO.</span>
                <input
                  type="text"
                  className="mono"
                  value={train2No}
                  onChange={(e) => setTrain2No(e.target.value)}
                  placeholder="Connecting train number"
                  required
                />
              </label>
            </>
          )}

          <label className="tt-field">
            <span className="tt-label">TO STATION</span>
            <input
              type="text"
              list="station-codes"
              value={toStation}
              onChange={(e) => setToStation(e.target.value)}
              placeholder="Enter destination code (e.g. HYB)"
              required
            />
          </label>

          <label className="tt-field">
            <span className="tt-label">SERVICE DATE</span>
            <input
              type="date"
              className="mono"
              value={serviceDate}
              onChange={(e) => setServiceDate(e.target.value)}
              required
            />
          </label>
        </div>

        <datalist id="station-codes">
          {Object.entries(STATION_PRESETS).map(([code, name]) => (
            <option key={code} value={`${code} · ${name}`} />
          ))}
        </datalist>

        {formError && (
          <div className="error-banner" role="alert">
            {formError}
          </div>
        )}

        <button
          type="submit"
          className="btn btn-primary btn-block"
          disabled={submitting || !isFormComplete}
        >
          {submitting ? 'Checking Connection...' : 'Check Connection Survival'}
        </button>
      </form>

      <div className="info-footnote">
        Computes real-time fog delay risk, speed, and transfer catch probability
        using Indian Railways historical &amp; live telemetry.
      </div>
    </div>
  );
};
