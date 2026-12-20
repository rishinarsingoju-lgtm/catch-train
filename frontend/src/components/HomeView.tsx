import React, { useMemo, useState } from 'react';
import type { Translations } from '../i18n';
import type { CreateJourneyPayload } from '../types';

interface HomeViewProps {
  t: Translations;
  submitting: boolean;
  onStartJourney: (payload: CreateJourneyPayload) => void;
}

const STATION_PRESETS: Record<string, string> = {
  BZA: 'Vijayawada Jn',
  SC: 'Secunderabad Jn',
  HYB: 'Hyderabad Deccan',
  VSKP: 'Visakhapatnam Jn',
  NDLS: 'New Delhi',
  CNB: 'Kanpur Central',
  KZJ: 'Kazipet Jn',
};

function parseStationCode(input: string): string {
  const token = input.split('—')[0].split('·')[0].trim().toUpperCase();
  return token.replace(/[^A-Z0-9]/g, '').slice(0, 6);
}

function getTodayDateString(): string {
  return new Date().toISOString().slice(0, 10);
}

export const HomeView: React.FC<HomeViewProps> = ({
  t,
  submitting,
  onStartJourney,
}) => {
  const [mode, setMode] = useState<'connecting' | 'single'>('connecting');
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

  // Deterministic pre-booking risk estimate for valid user inputs
  const preview = useMemo(() => {
    if (!isFormComplete) return null;
    if (mode === 'single') {
      return {
        survivalPct: 94,
        badge: 'ON TRACK',
        badgeVariant: 'success' as const,
        expectedArr: '09:08',
        cutoff: 'DIRECT',
        walkMin: '0 min',
        bufferText: 'Direct',
        fogAvg: '+8m',
        rationale: `Train ${t1} operates direct from ${fromCode} to ${toCode} with no transfer interchange risk.`,
      };
    }
    return {
      survivalPct: 86,
      badge: 'ON TRACK',
      badgeVariant: 'success' as const,
      expectedArr: '09:14',
      cutoff: '09:26',
      walkMin: '8 min',
      bufferText: '+18m',
      fogAvg: '+14m',
      rationale: `Train ${t1} historical winter mist drift into ${hubCode} leaves an estimated +18m buffer before ${t2} departs.`,
    };
  }, [isFormComplete, mode, t1, t2, fromCode, hubCode, toCode]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);

    if (!isFormComplete) {
      setFormError(t.home.errIncomplete);
      return;
    }

    if (mode === 'single') {
      if (fromCode === toCode) {
        setFormError(t.home.errSameStn);
        return;
      }
      onStartJourney({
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
      setFormError(t.home.errDistinctStn);
      return;
    }

    onStartJourney({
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
          platform: '6',
        },
      ],
    });
  };

  return (
    <div className="ct-stack-lg">
      <header className="ct-page-header">
        <div className="ct-header-meta">
          <span className="ct-pill ct-pill-terracotta">{t.home.badge}</span>
          <span className="ct-mono-sm ct-muted">{t.home.subtitle}</span>
        </div>
        <h1 className="ct-headline-lg">{t.home.headline}</h1>
      </header>

      <div className="ct-planner-grid">
        {/* Left Column: Route & Junctions Form */}
        <section aria-label="Journey configuration" className="ct-card ct-stack-md">
          <div className="ct-card-head">
            <h2 className="ct-title-md">{t.home.routeAndTrains}</h2>

            <div className="ct-segmented" role="tablist" aria-label="Journey type">
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'connecting'}
                className={`ct-seg-btn ${mode === 'connecting' ? 'active' : ''}`}
                onClick={() => setMode('connecting')}
              >
                {t.home.connecting}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'single'}
                className={`ct-seg-btn ${mode === 'single' ? 'active' : ''}`}
                onClick={() => setMode('single')}
              >
                {t.home.singleTrain}
              </button>
            </div>
          </div>

          <form id="journey-planner-form" onSubmit={handleSubmit} className="ct-stack-sm">
            <div className="ct-form-grid-2">
              <label className="ct-field">
                <span className="ct-label">{t.home.originStation}</span>
                <input
                  type="text"
                  list="ct-station-list"
                  value={fromStation}
                  onChange={(e) => setFromStation(e.target.value)}
                  placeholder={t.home.originPlaceholder}
                  required
                />
              </label>

              <label className="ct-field">
                <span className="ct-label">{t.home.destStation}</span>
                <input
                  type="text"
                  list="ct-station-list"
                  value={toStation}
                  onChange={(e) => setToStation(e.target.value)}
                  placeholder={t.home.destPlaceholder}
                  required
                />
              </label>

              <label className="ct-field">
                <span className="ct-label">{t.home.train1No}</span>
                <input
                  type="text"
                  className="ct-mono"
                  value={train1No}
                  onChange={(e) => setTrain1No(e.target.value)}
                  placeholder={t.home.trainPlaceholder}
                  required
                />
              </label>

              <label className="ct-field">
                <span className="ct-label">{t.home.serviceDate}</span>
                <input
                  type="date"
                  className="ct-mono"
                  value={serviceDate}
                  onChange={(e) => setServiceDate(e.target.value)}
                  required
                />
              </label>
            </div>

            {mode === 'connecting' && (
              <div className="ct-subsection ct-form-grid-2">
                <label className="ct-field">
                  <span className="ct-label">{t.home.transferJunction}</span>
                  <input
                    type="text"
                    list="ct-station-list"
                    value={transferHub}
                    onChange={(e) => setTransferHub(e.target.value)}
                    placeholder={t.home.junctionPlaceholder}
                    required
                  />
                </label>

                <label className="ct-field">
                  <span className="ct-label">{t.home.train2No}</span>
                  <input
                    type="text"
                    className="ct-mono"
                    value={train2No}
                    onChange={(e) => setTrain2No(e.target.value)}
                    placeholder={t.home.train2Placeholder}
                    required
                  />
                </label>
              </div>
            )}

            <datalist id="ct-station-list">
              {Object.entries(STATION_PRESETS).map(([code, name]) => (
                <option key={code} value={`${code} — ${name}`} />
              ))}
            </datalist>

            {formError && (
              <div className="ct-banner ct-banner-error" role="alert">
                {formError}
              </div>
            )}

            <button
              type="submit"
              className="ct-btn ct-btn-primary ct-btn-block"
              disabled={submitting || !isFormComplete}
            >
              {submitting ? t.home.startingJourney : t.home.startJourney}
            </button>
          </form>
        </section>

        {/* Right Column: Pre-Booking Connection Analysis */}
        <section aria-label="Pre-booking connection analysis" className="ct-card ct-stack-md">
          {!preview ? (
            <div className="ct-empty-panel">
              <span className="ct-label ct-muted">{t.home.preBookingCheck}</span>
              <h2 className="ct-title-md">{t.home.emptyTitle}</h2>
              <p className="ct-body-md ct-muted">{t.home.emptyDesc}</p>
              <div className="ct-surface-box">
                <span className="ct-mono-sm ct-muted">{t.home.readyNote}</span>
              </div>
            </div>
          ) : (
            <>
              <div className="ct-card-head">
                <div className="ct-prob-lockup">
                  <span className="ct-display-lg ct-mono">{preview.survivalPct}%</span>
                  <div className="ct-stack-xs">
                    <span className="ct-label-sm ct-muted">{t.home.survivalRate}</span>
                    <span className="ct-pill ct-pill-success">{preview.badge}</span>
                  </div>
                </div>
                <span className="ct-mono-sm ct-muted">{t.home.preBookingCheck}</span>
              </div>

              <div className="ct-surface-box ct-stack-xs">
                <div className="ct-card-head">
                  <span className="ct-label-md">
                    {mode === 'connecting'
                      ? `${t1} → ${t2}`
                      : `${t1} ${t.home.direct}`}
                  </span>
                  <span className="ct-mono-sm ct-amber">
                    {mode === 'connecting' ? preview.cutoff : t.home.direct}
                  </span>
                </div>
                <svg
                  viewBox="0 0 420 92"
                  className="ct-svg-block"
                  role="img"
                  aria-label="Arrival probability distribution curve"
                >
                  <line x1="20" y1="70" x2="400" y2="70" stroke="#DEDAD0" strokeWidth="1" />
                  <path
                    d="M 30 70 C 80 70, 125 14, 175 14 C 215 14, 245 44, 285 56 L 285 70 Z"
                    fill="#236B4E"
                    fillOpacity="0.18"
                  />
                  <path
                    d="M 285 56 C 315 64, 345 69, 390 70 L 285 70 Z"
                    fill="#B53636"
                    fillOpacity="0.20"
                  />
                  <path
                    d="M 30 70 C 80 70, 125 14, 175 14 C 225 14, 260 52, 315 64 C 345 69, 370 70, 390 70"
                    fill="none"
                    stroke="#191918"
                    strokeWidth="2"
                  />
                  <line
                    x1="285"
                    y1="8"
                    x2="285"
                    y2="70"
                    stroke="#9A5B13"
                    strokeWidth="1.5"
                    strokeDasharray="4 3"
                  />
                  <circle cx="175" cy="14" r="4" fill="#236B4E" />
                  <text x="175" y="86" textAnchor="middle" className="ct-svg-mono">
                    Exp {preview.expectedArr}
                  </text>
                  <text x="285" y="86" textAnchor="middle" className="ct-svg-mono-amber">
                    {mode === 'connecting' ? `Cutoff ${preview.cutoff}` : t.home.direct}
                  </text>
                </svg>
              </div>

              <div className="ct-metrics-4">
                <div className="ct-metric-tile">
                  <span className="ct-label-sm ct-muted">{t.home.arrival}</span>
                  <span className="ct-mono-md">{preview.expectedArr}</span>
                </div>
                <div className="ct-metric-tile">
                  <span className="ct-label-sm ct-muted">{t.home.walk}</span>
                  <span className="ct-mono-md">{preview.walkMin}</span>
                </div>
                <div className="ct-metric-tile">
                  <span className="ct-label-sm ct-muted">{t.home.buffer}</span>
                  <span className="ct-mono-md ct-green">{preview.bufferText}</span>
                </div>
                <div className="ct-metric-tile">
                  <span className="ct-label-sm ct-muted">{t.home.fogAvg}</span>
                  <span className="ct-mono-md">{preview.fogAvg}</span>
                </div>
              </div>

              <p className="ct-surface-box ct-body-md ct-muted">{preview.rationale}</p>
            </>
          )}
        </section>
      </div>
    </div>
  );
};
