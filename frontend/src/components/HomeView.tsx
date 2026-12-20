import React, { useMemo, useState } from 'react';
import { STATIONS_GEO, haversineKm } from '../data/stationsGeo';
import type { Translations } from '../i18n';
import type { CreateJourneyPayload } from '../types';

interface HomeViewProps {
  t: Translations;
  submitting: boolean;
  onStartJourney: (payload: CreateJourneyPayload) => void;
}

function parseStationCode(input: string): string {
  const token = input.split('—')[0].split('·')[0].trim().toUpperCase();
  return token.replace(/[^A-Z0-9]/g, '').slice(0, 6);
}

function getTodayDateString(): string {
  return new Date().toISOString().slice(0, 10);
}

function addDaysIsoDate(isoDate: string, days: number): string {
  const dt = new Date(`${isoDate}T00:00:00Z`);
  dt.setUTCDate(dt.getUTCDate() + days);
  return dt.toISOString().slice(0, 10);
}

function buildUtcTimestamp(baseDate: string, hhmm: string, minAfterIso?: string): string {
  let candidate = `${baseDate}T${hhmm}:00Z`;
  if (minAfterIso && Date.parse(candidate) <= Date.parse(minAfterIso)) {
    const nextDate = addDaysIsoDate(minAfterIso.slice(0, 10), 1);
    candidate = `${nextDate}T${hhmm}:00Z`;
    if (Date.parse(candidate) <= Date.parse(minAfterIso)) {
      const plusTwo = addDaysIsoDate(nextDate, 1);
      candidate = `${plusTwo}T${hhmm}:00Z`;
    }
  }
  return candidate;
}

export const HomeView: React.FC<HomeViewProps> = ({
  t,
  submitting,
  onStartJourney,
}) => {
  const [mode, setMode] = useState<'connecting' | 'single'>('connecting');
  const [fromStation, setFromStation] = useState('');
  const [train1No, setTrain1No] = useState('');
  const [leg1DepTime, setLeg1DepTime] = useState('');
  const [leg1ArrTime, setLeg1ArrTime] = useState('');
  const [transferHub, setTransferHub] = useState('');
  const [train2No, setTrain2No] = useState('');
  const [leg2DepTime, setLeg2DepTime] = useState('');
  const [leg2ArrTime, setLeg2ArrTime] = useState('');
  const [toStation, setToStation] = useState('');
  const [serviceDate, setServiceDate] = useState(getTodayDateString);
  const [formError, setFormError] = useState<string | null>(null);

  const fromCode = parseStationCode(fromStation);
  const hubCode = parseStationCode(transferHub);
  const toCode = parseStationCode(toStation);
  const t1 = train1No.trim();
  const t2 = train2No.trim();

  const isFormComplete =
    Boolean(fromCode && t1 && toCode && serviceDate && leg1DepTime && leg1ArrTime) &&
    (mode === 'single' || Boolean(hubCode && t2 && leg2DepTime && leg2ArrTime));

  const scheduleSummary = useMemo(() => {
    if (!isFormComplete) return null;
    const distanceKm =
      mode === 'single'
        ? haversineKm(fromCode, toCode)
        : haversineKm(fromCode, hubCode) + haversineKm(hubCode, toCode);

    const dep1Iso = buildUtcTimestamp(serviceDate, leg1DepTime);
    const arr1Iso = buildUtcTimestamp(serviceDate, leg1ArrTime, dep1Iso);
    if (mode === 'single') {
      return {
        distanceKm,
        dep1Iso,
        arr1Iso,
        dep2Iso: null,
        arr2Iso: null,
        scheduledLayoverMin: null,
      };
    }

    const dep2Iso = buildUtcTimestamp(arr1Iso.slice(0, 10), leg2DepTime, arr1Iso);
    const arr2Iso = buildUtcTimestamp(dep2Iso.slice(0, 10), leg2ArrTime, dep2Iso);
    const layoverMin = Math.round((Date.parse(dep2Iso) - Date.parse(arr1Iso)) / 60_000);
    return {
      distanceKm,
      dep1Iso,
      arr1Iso,
      dep2Iso,
      arr2Iso,
      scheduledLayoverMin: layoverMin,
    };
  }, [
    isFormComplete,
    mode,
    fromCode,
    hubCode,
    toCode,
    serviceDate,
    leg1DepTime,
    leg1ArrTime,
    leg2DepTime,
    leg2ArrTime,
  ]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);

    if (!isFormComplete || !scheduleSummary) {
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
            scheduledDeparture: scheduleSummary.dep1Iso,
            scheduledArrival: scheduleSummary.arr1Iso,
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
          scheduledDeparture: scheduleSummary.dep1Iso,
          scheduledArrival: scheduleSummary.arr1Iso,
          platform: '1',
        },
        {
          legIndex: 2,
          trainNo: t2,
          serviceDate: scheduleSummary.dep2Iso!.slice(0, 10),
          fromStationCode: hubCode,
          toStationCode: toCode,
          scheduledDeparture: scheduleSummary.dep2Iso!,
          scheduledArrival: scheduleSummary.arr2Iso!,
          platform: '4',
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
        {/* Left Column: Route & Timetable Inputs */}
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

              <label className="ct-field">
                <span className="ct-label">Train 1 Dep (UTC)</span>
                <input
                  type="time"
                  className="ct-mono"
                  value={leg1DepTime}
                  onChange={(e) => setLeg1DepTime(e.target.value)}
                  required
                />
              </label>

              <label className="ct-field">
                <span className="ct-label">Train 1 Arr (UTC)</span>
                <input
                  type="time"
                  className="ct-mono"
                  value={leg1ArrTime}
                  onChange={(e) => setLeg1ArrTime(e.target.value)}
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

                <label className="ct-field">
                  <span className="ct-label">Train 2 Dep (UTC)</span>
                  <input
                    type="time"
                    className="ct-mono"
                    value={leg2DepTime}
                    onChange={(e) => setLeg2DepTime(e.target.value)}
                    required
                  />
                </label>

                <label className="ct-field">
                  <span className="ct-label">Train 2 Arr (UTC)</span>
                  <input
                    type="time"
                    className="ct-mono"
                    value={leg2ArrTime}
                    onChange={(e) => setLeg2ArrTime(e.target.value)}
                    required
                  />
                </label>
              </div>
            )}

            <datalist id="ct-station-list">
              {Object.values(STATIONS_GEO).map((stn) => (
                <option key={stn.code} value={`${stn.code} — ${stn.name}`} />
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

        {/* Right Column: Honest Pre-Telemetry Summary */}
        <section aria-label="Pre-booking connection analysis" className="ct-card ct-stack-md">
          {!scheduleSummary ? (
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
                  <span className="ct-display-lg ct-mono ct-muted">—</span>
                  <div className="ct-stack-xs">
                    <span className="ct-label-sm ct-muted">{t.home.survivalRate}</span>
                    <span className="ct-pill ct-pill-neutral ct-mono">
                      AWAITING TELEMETRY
                    </span>
                  </div>
                </div>
                <span className="ct-mono-sm ct-muted">
                  {scheduleSummary.distanceKm} km
                </span>
              </div>

              <div className="ct-surface-box ct-stack-xs">
                <div className="ct-card-head">
                  <span className="ct-label-md">
                    {mode === 'connecting'
                      ? `${fromCode} (${t1}) → ${hubCode} → ${toCode} (${t2})`
                      : `${fromCode} (${t1}) → ${toCode}`}
                  </span>
                  <span className="ct-mono-sm ct-muted">{serviceDate}</span>
                </div>
                <p className="ct-body-md ct-muted">
                  Your timetable times are sent to AWS as entered. Survival probability and delays stay empty until live telemetry or a simulation runs.
                </p>
              </div>

              <div className="ct-metrics-4">
                <div className="ct-metric-tile">
                  <span className="ct-label-sm ct-muted">{t.home.arrival}</span>
                  <span className="ct-mono-md">{leg1ArrTime} UTC</span>
                </div>
                <div className="ct-metric-tile">
                  <span className="ct-label-sm ct-muted">
                    {mode === 'connecting' ? 'LAYOVER' : t.home.walk}
                  </span>
                  <span className="ct-mono-md">
                    {scheduleSummary.scheduledLayoverMin !== null
                      ? `${scheduleSummary.scheduledLayoverMin} min`
                      : '—'}
                  </span>
                </div>
                <div className="ct-metric-tile">
                  <span className="ct-label-sm ct-muted">{t.home.buffer}</span>
                  <span className="ct-mono-md ct-muted">—</span>
                </div>
                <div className="ct-metric-tile">
                  <span className="ct-label-sm ct-muted">CORRIDOR</span>
                  <span className="ct-mono-md">{scheduleSummary.distanceKm} km</span>
                </div>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
};
