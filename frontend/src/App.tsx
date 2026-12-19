import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  acknowledgeAlert,
  confirmAlternative,
  createJourney,
  createShareLink,
  getAlternatives,
  getJourney,
  getSharedJourney,
  listJourneyAlerts,
  listJourneys,
  runSimulator,
  selectAlternative,
} from './api';
import { AlertsView } from './components/AlertsView';
import { CatchProbabilityCard } from './components/CatchProbabilityCard';
import { CorridorMap } from './components/CorridorMap';
import { HomeView } from './components/HomeView';
import { PlanBModal } from './components/PlanBModal';
import { SettingsView } from './components/SettingsView';
import { ShareCircleModal } from './components/ShareCircleModal';
import { SimFab } from './components/SimFab';
import { StationAssistView } from './components/StationAssistView';
import type {
  AlertItem,
  CreateJourneyPayload,
  Journey,
  JourneyRisk,
  PlanBAlternative,
  SharedPublicView,
  ShareResponse,
  SimulatorScenario,
  UserPreferences,
} from './types';

type AppRoute = 'home' | 'journey' | 'alerts' | 'settings';

function formatTimetableDate(): string {
  const now = new Date();
  return now
    .toLocaleDateString('en-GB', {
      weekday: 'short',
      day: '2-digit',
      month: 'short',
      year: 'numeric',
    })
    .toUpperCase();
}

export const App: React.FC = () => {
  const [route, setRoute] = useState<AppRoute>('home');
  const [journey, setJourney] = useState<Journey | null>(null);
  const [risk, setRisk] = useState<JourneyRisk | null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [preferences, setPreferences] = useState<UserPreferences>({
    language: 'en',
    batterySaver: false,
    gpsConsent: true,
    notificationsEnabled: true,
  });

  const [submittingJourney, setSubmittingJourney] = useState(false);
  const [runningScenario, setRunningScenario] =
    useState<SimulatorScenario | null>(null);
  const [ackingId, setAckingId] = useState<string | null>(null);
  const [showStationAssist, setShowStationAssist] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Plan B Modal
  const [planBOpen, setPlanBOpen] = useState(false);
  const [planBLoading, setPlanBLoading] = useState(false);
  const [alternatives, setAlternatives] = useState<PlanBAlternative[]>([]);
  const [redirectUrl, setRedirectUrl] = useState<string | null>(null);
  const [busyPlanId, setBusyPlanId] = useState<string | null>(null);
  const autoOpenedForRiskRef = useRef<string | null>(null);

  // Share Circle Modal
  const [shareOpen, setShareOpen] = useState(false);
  const [shareLoading, setShareLoading] = useState(false);
  const [shareData, setShareData] = useState<ShareResponse | null>(null);
  const [sharePreview, setSharePreview] = useState<SharedPublicView | null>(null);

  const refreshJourneyState = useCallback(async (journeyId: string) => {
    const [detail, alertList] = await Promise.all([
      getJourney(journeyId),
      listJourneyAlerts(journeyId),
    ]);
    setJourney(detail.journey);
    setRisk(detail.latestRisk);
    setAlerts(alertList);
  }, []);

  useEffect(() => {
    listJourneys()
      .then((list) => {
        if (list.length > 0) {
          return refreshJourneyState(list[0].journeyId);
        }
        return undefined;
      })
      .catch(() => undefined);
  }, [refreshJourneyState]);

  const openPlanBModal = useCallback(async (journeyId: string) => {
    setPlanBOpen(true);
    setPlanBLoading(true);
    setRedirectUrl(null);
    try {
      const alts = await getAlternatives(journeyId);
      setAlternatives(alts);
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : 'Failed to load backup options.'
      );
    } finally {
      setPlanBLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!journey || !risk) return;
    if (risk.survivalPercentage < 60 && journey.status !== 'RECOVERING') {
      if (autoOpenedForRiskRef.current !== risk.evaluatedAt) {
        autoOpenedForRiskRef.current = risk.evaluatedAt;
        void openPlanBModal(journey.journeyId);
      }
    }
  }, [journey, risk, openPlanBModal]);

  const handleSubmitJourney = async (payload: CreateJourneyPayload) => {
    setSubmittingJourney(true);
    setErrorMsg(null);
    try {
      const created = await createJourney({
        ...payload,
        preferences,
      });
      await refreshJourneyState(created.journeyId);
      setRoute('journey');
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : 'Could not create journey.'
      );
    } finally {
      setSubmittingJourney(false);
    }
  };

  const handleRunScenario = async (scenario: SimulatorScenario) => {
    if (!journey) return;
    setRunningScenario(scenario);
    setErrorMsg(null);
    try {
      await runSimulator({
        scenario,
        journeyId: journey.journeyId,
        trainNo: journey.legs[0]?.trainNo,
        serviceDate: journey.legs[0]?.serviceDate,
        steps: 8,
      });
      await refreshJourneyState(journey.journeyId);
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : 'Telemetry simulation failed.'
      );
    } finally {
      setRunningScenario(null);
    }
  };

  const handleAckAlert = async (alertId: string) => {
    if (!journey) return;
    setAckingId(alertId);
    setErrorMsg(null);
    try {
      await acknowledgeAlert(journey.journeyId, alertId);
      await refreshJourneyState(journey.journeyId);
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : 'Could not acknowledge alert.'
      );
    } finally {
      setAckingId(null);
    }
  };

  const handleSelectAlt = async (planId: string) => {
    if (!journey) return;
    try {
      const res = await selectAlternative(journey.journeyId, planId);
      setRedirectUrl(res.redirectUrl);
      setAlternatives(await getAlternatives(journey.journeyId));
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : 'Could not select alternative.'
      );
    }
  };

  const handleConfirmBooked = async (planId: string) => {
    if (!journey) return;
    setBusyPlanId(planId);
    setErrorMsg(null);
    try {
      await confirmAlternative(journey.journeyId, planId);
      setAlternatives(await getAlternatives(journey.journeyId));
      await refreshJourneyState(journey.journeyId);
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : 'Could not confirm booking.'
      );
    } finally {
      setBusyPlanId(null);
    }
  };

  const handleOpenShare = async () => {
    if (!journey) return;
    setShareOpen(true);
    setShareLoading(true);
    setSharePreview(null);
    try {
      const created = await createShareLink(journey.journeyId);
      setShareData(created);
      setSharePreview(await getSharedJourney(created.token));
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : 'Could not generate share link.'
      );
    } finally {
      setShareLoading(false);
    }
  };

  const openAlerts = alerts.filter((a) => {
    const st = a.state || a.status;
    return st === 'OPEN' || st === 'SEEN' || st === 'ESCALATED';
  });
  const activeTier1Alert = openAlerts[0];

  const navItems: { id: AppRoute; label: string; count?: number }[] = [
    { id: 'home', label: 'Home' },
    { id: 'journey', label: 'Journey' },
    { id: 'alerts', label: 'Alerts', count: openAlerts.length },
    { id: 'settings', label: 'Settings' },
  ];

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <span className="crest" aria-hidden="true">
              IR
            </span>
            <span className="wordmark">CATCH TRAIN</span>
          </div>

          <nav className="desktop-nav" aria-label="Primary navigation">
            {navItems.map((item) => (
              <button
                key={item.id}
                type="button"
                className={`top-nav-btn ${route === item.id ? 'active' : ''}`}
                onClick={() => setRoute(item.id)}
              >
                {item.label}
                {item.count ? (
                  <span className="nav-count mono">{item.count}</span>
                ) : null}
              </button>
            ))}
          </nav>

          <div className="date-stamp mono">{formatTimetableDate()}</div>
        </div>
      </header>

      <main className="page-container">
        {errorMsg && (
          <div className="error-banner" role="alert">
            <span>{errorMsg}</span>
            <button
              type="button"
              className="btn-icon"
              onClick={() => setErrorMsg(null)}
            >
              ✕
            </button>
          </div>
        )}

        {route === 'home' && (
          <HomeView
            submitting={submittingJourney}
            onSubmitJourney={(payload) => void handleSubmitJourney(payload)}
          />
        )}

        {route === 'journey' && (
          <div className="stack">
            <div className="page-head">
              <span className="eyebrow">ACTIVE TIMETABLE</span>
              <h1 className="page-title">
                {journey ? journey.title || 'Active Journey' : 'No Active Journey'}
              </h1>
            </div>

            {!journey ? (
              <div className="card empty-state">
                <p>No journey has been set up for this session yet.</p>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => setRoute('home')}
                >
                  Setup Journey on Home
                </button>
              </div>
            ) : (
              <>
                {risk && risk.survivalPercentage < 60 && activeTier1Alert && (
                  <div className="tier1-banner" role="status">
                    <div>
                      <div className="tier1-title">{activeTier1Alert.title}</div>
                      <div className="tier1-msg">{activeTier1Alert.message}</div>
                    </div>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={ackingId === activeTier1Alert.alertId}
                      onClick={() => void handleAckAlert(activeTier1Alert.alertId)}
                    >
                      {ackingId === activeTier1Alert.alertId
                        ? 'Saving...'
                        : 'Acknowledge'}
                    </button>
                  </div>
                )}

                <CatchProbabilityCard
                  journey={journey}
                  risk={risk}
                  onOpenPlanB={() => void openPlanBModal(journey.journeyId)}
                  onOpenShare={() => void handleOpenShare()}
                />

                <CorridorMap journey={journey} risk={risk} />

                <div className="timetable-card">
                  {journey.legs.map((leg) => (
                    <div key={leg.legIndex} className="tt-leg-row">
                      <div>
                        <div className="tt-leg-train mono">
                          LEG {leg.legIndex} · TRAIN {leg.trainNo}
                          {leg.trainName ? ` · ${leg.trainName}` : ''}
                        </div>
                        <div className="tt-leg-route">
                          {leg.fromStationCode} → {leg.toStationCode}
                          {leg.platform ? ` · PF ${leg.platform}` : ''}
                        </div>
                      </div>
                      <div className="tt-leg-time mono">
                        {leg.scheduledDeparture.slice(11, 16)} →{' '}
                        {leg.scheduledArrival.slice(11, 16)} UTC
                      </div>
                    </div>
                  ))}
                </div>

                {journey.legs.length >= 2 && (
                  <div>
                    <button
                      type="button"
                      className="link-btn"
                      onClick={() => setShowStationAssist((v) => !v)}
                    >
                      {showStationAssist
                        ? 'Hide Transfer Platform Routing'
                        : 'Show Transfer Platform Routing (BZA / SC)'}
                    </button>
                  </div>
                )}

                {showStationAssist && <StationAssistView />}
              </>
            )}
          </div>
        )}

        {route === 'alerts' && (
          <AlertsView
            alerts={alerts}
            ackingId={ackingId}
            onAcknowledge={(id) => void handleAckAlert(id)}
          />
        )}

        {route === 'settings' && (
          <SettingsView
            preferences={preferences}
            onPreferencesChange={setPreferences}
          />
        )}
      </main>

      {/* Mobile Bottom Tab Bar */}
      <nav className="bottom-nav" aria-label="Mobile navigation">
        {navItems.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`bottom-tab ${route === item.id ? 'active' : ''}`}
            onClick={() => setRoute(item.id)}
          >
            <span className="bottom-tab-label">{item.label}</span>
            {item.count ? (
              <span className="nav-count mono">{item.count}</span>
            ) : null}
          </button>
        ))}
      </nav>

      <SimFab
        hasJourney={Boolean(journey)}
        runningScenario={runningScenario}
        onRunScenario={(sc) => void handleRunScenario(sc)}
      />

      <PlanBModal
        open={planBOpen}
        loading={planBLoading}
        alternatives={alternatives}
        selectedRedirectUrl={redirectUrl}
        busyPlanId={busyPlanId}
        onClose={() => setPlanBOpen(false)}
        onSelect={(pid) => void handleSelectAlt(pid)}
        onConfirmBooked={(pid) => void handleConfirmBooked(pid)}
      />

      <ShareCircleModal
        open={shareOpen}
        loading={shareLoading}
        share={shareData}
        preview={sharePreview}
        onClose={() => setShareOpen(false)}
      />
    </div>
  );
};

export default App;
