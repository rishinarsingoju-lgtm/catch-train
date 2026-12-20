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
  loadOfflineSnapshot,
  runSimulator,
  saveOfflineSnapshot,
  selectAlternative,
} from './api';
import { AlertsView } from './components/AlertsView';
import { HomeView } from './components/HomeView';
import { JourneyCircleModal } from './components/JourneyCircleModal';
import { MyJourneyView } from './components/MyJourneyView';
import { OfflineCardModal } from './components/OfflineCardModal';
import { PlanBModal } from './components/PlanBModal';
import { SettingsView } from './components/SettingsView';
import { SimFab } from './components/SimFab';
import { StationAssistModal } from './components/StationAssistModal';
import { buildBaselineRiskFromSchedule } from './data/stationsGeo';
import { getTranslations } from './i18n';
import type {
  AlertItem,
  CreateJourneyPayload,
  Journey,
  JourneyRisk,
  OfflineSnapshot,
  PlanBAlternative,
  SharedPublicView,
  ShareResponse,
  SimulatorScenario,
  UserPreferences,
} from './types';

const LANG_STORAGE_KEY = 'catch-train.language';

function getInitialLanguage(): 'en' | 'hi' {
  const saved = window.localStorage.getItem(LANG_STORAGE_KEY);
  return saved === 'hi' ? 'hi' : 'en';
}

type AppRoute = 'home' | 'journey' | 'alerts' | 'settings';

const BrandMark: React.FC<{ size?: number }> = ({ size = 26 }) => (
  <svg width={size} height={size} viewBox="0 0 28 28" fill="none" aria-hidden="true">
    <rect width="28" height="28" rx="6" fill="#B85D3B" />
    <path
      d="M6 10H22M6 14H18M6 18H14"
      stroke="#FAF9F5"
      strokeWidth="2"
      strokeLinecap="round"
    />
    <circle cx="20" cy="18" r="2.5" fill="#FAF9F5" />
  </svg>
);

function buildSimulatedRiskOverlay(
  j: Journey,
  prevRisk: JourneyRisk | null,
  scenario: SimulatorScenario
): JourneyRisk {
  const base = buildBaselineRiskFromSchedule(j);
  const nowIso = new Date().toISOString().replace('.000Z', 'Z');
  const walkMin = prevRisk?.requiredTransferMinutes ?? base.requiredTransferMinutes;
  const schedBuf = base.scheduledBufferMinutes;

  const scenarioMap: Record<
    SimulatorScenario,
    { delay: number; fog: string; tier: JourneyRisk['freshnessTier']; pct: number; level: JourneyRisk['overallRiskLevel']; rec: string }
  > = {
    NORMAL: { delay: 0, fog: 'NONE', tier: 'FRESH', pct: Math.max(88, base.survivalPercentage), level: 'ON_TRACK', rec: 'PROCEED' },
    DENSE_FOG: { delay: 36, fog: 'SEVERE', tier: 'FRESH', pct: 34, level: 'HIGH_RISK', rec: 'PREPARE_PLAN_B' },
    CONGESTION: { delay: 22, fog: 'MODERATE', tier: 'FRESH', pct: 58, level: 'HIGH_RISK', rec: 'MONITOR_CLOSELY' },
    UNSCHEDULED_HALT: { delay: 48, fog: 'MODERATE', tier: 'FRESH', pct: 18, level: 'CRITICAL', rec: 'ACTIVATE_PLAN_B' },
    API_BLACKOUT: { delay: 28, fog: 'DENSE', tier: 'SLIGHTLY_STALE', pct: 46, level: 'HIGH_RISK', rec: 'GPS_FALLBACK_ACTIVE' },
    RECOVERY: { delay: 6, fog: 'LIGHT', tier: 'FRESH', pct: 86, level: 'ON_TRACK', rec: 'PROCEED' },
  };

  const cfg = scenarioMap[scenario];
  const baseArrMs = Date.parse(base.projectedArrivalA1 || j.legs[0]?.scheduledArrival || nowIso);
  const projArrIso = Number.isNaN(baseArrMs)
    ? nowIso
    : new Date(baseArrMs + cfg.delay * 60_000).toISOString().replace('.000Z', 'Z');

  return {
    ...base,
    evaluatedAt: nowIso,
    overallRiskLevel: cfg.level,
    survivalProbability: Number((cfg.pct / 100).toFixed(2)),
    survivalPercentage: cfg.pct,
    missProbability: Number((1 - cfg.pct / 100).toFixed(2)),
    riskScore: 100 - cfg.pct,
    inboundDelayMinutes: cfg.delay,
    projectedBufferMinutes: schedBuf - walkMin - cfg.delay,
    fogSeverity: cfg.fog,
    freshnessTier: cfg.tier,
    showAsLive: true,
    projectedArrivalA1: projArrIso,
    recommendation: cfg.rec,
  };
}

export const App: React.FC = () => {
  const [route, setRoute] = useState<AppRoute>('home');
  const [journey, setJourney] = useState<Journey | null>(null);
  const [risk, setRisk] = useState<JourneyRisk | null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [alternatives, setAlternatives] = useState<PlanBAlternative[]>([]);
  const [offlineSnapshot, setOfflineSnapshot] = useState<OfflineSnapshot | null>(
    () => loadOfflineSnapshot()
  );
  const [preferences, setPreferences] = useState<UserPreferences>(() => ({
    language: getInitialLanguage(),
    batterySaver: false,
    gpsConsent: true,
    notificationsEnabled: true,
  }));

  const t = getTranslations(preferences.language);

  useEffect(() => {
    window.localStorage.setItem(LANG_STORAGE_KEY, preferences.language);
    document.documentElement.lang = preferences.language;
  }, [preferences.language]);

  const [submittingJourney, setSubmittingJourney] = useState(false);
  const [runningScenario, setRunningScenario] =
    useState<SimulatorScenario | null>(null);
  const [ackingId, setAckingId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Modals / Contextual Views
  const [planBOpen, setPlanBOpen] = useState(false);
  const [planBLoading, setPlanBLoading] = useState(false);
  const [redirectUrl, setRedirectUrl] = useState<string | null>(null);
  const [busyPlanId, setBusyPlanId] = useState<string | null>(null);
  const autoOpenedForRiskRef = useRef<string | null>(null);

  const [stationAssistOpen, setStationAssistOpen] = useState(false);
  const [offlineCardOpen, setOfflineCardOpen] = useState(false);

  const [shareOpen, setShareOpen] = useState(false);
  const [shareLoading, setShareLoading] = useState(false);
  const [shareData, setShareData] = useState<ShareResponse | null>(null);
  const [sharePreview, setSharePreview] = useState<SharedPublicView | null>(null);

  const persistSnapshot = useCallback(
    (j: Journey, r: JourneyRisk | null, alts: PlanBAlternative[]) => {
      const snap: OfflineSnapshot = {
        cachedAt: new Date().toISOString(),
        journey: j,
        risk: r,
        alternatives: alts,
      };
      saveOfflineSnapshot(snap);
      setOfflineSnapshot(snap);
    },
    []
  );

  const refreshJourneyState = useCallback(
    async (journeyId: string) => {
      try {
        const [detail, alertList] = await Promise.all([
          getJourney(journeyId),
          listJourneyAlerts(journeyId),
        ]);
        setJourney(detail.journey);
        setRisk(detail.latestRisk);
        setAlerts(alertList);
        persistSnapshot(detail.journey, detail.latestRisk, alternatives);
      } catch (err) {
        // Offline / network failure fallback to cached snapshot
        const cached = loadOfflineSnapshot();
        if (cached && cached.journey.journeyId === journeyId) {
          setJourney(cached.journey);
          setRisk(cached.risk);
          setAlternatives(cached.alternatives);
          setOfflineSnapshot(cached);
        } else {
          throw err;
        }
      }
    },
    [alternatives, persistSnapshot]
  );

  // Resume existing session journey if already created (remains empty-state first for new sessions)
  useEffect(() => {
    listJourneys()
      .then((list) => {
        if (list.length > 0) {
          return refreshJourneyState(list[0].journeyId);
        }
        return undefined;
      })
      .catch(() => {
        const cached = loadOfflineSnapshot();
        if (cached) {
          setJourney(cached.journey);
          setRisk(cached.risk);
          setAlternatives(cached.alternatives);
        }
      });
  }, [refreshJourneyState]);

  // Battery Saver (15s vs 60s) periodic refresh when a journey is active
  useEffect(() => {
    if (!journey) return;
    const intervalMs = preferences.batterySaver ? 15000 : 30000;
    const timer = window.setInterval(() => {
      void refreshJourneyState(journey.journeyId).catch(() => undefined);
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [journey, preferences.batterySaver, refreshJourneyState]);

  const openPlanBModal = useCallback(
    async (journeyId: string) => {
      setPlanBOpen(true);
      setPlanBLoading(true);
      setRedirectUrl(null);
      try {
        const alts = await getAlternatives(journeyId);
        setAlternatives(alts);
        if (journey) {
          persistSnapshot(journey, risk, alts);
        }
      } catch (err) {
        setErrorMsg(
          err instanceof Error ? err.message : 'Failed to load Plan B options.'
        );
      } finally {
        setPlanBLoading(false);
      }
    },
    [journey, risk, persistSnapshot]
  );

  // Auto-open Plan B when survival drops < 60%
  useEffect(() => {
    if (!journey || !risk) return;
    if (risk.survivalPercentage < 60 && journey.status !== 'RECOVERING') {
      if (autoOpenedForRiskRef.current !== risk.evaluatedAt) {
        autoOpenedForRiskRef.current = risk.evaluatedAt;
        void openPlanBModal(journey.journeyId);
      }
    }
  }, [journey, risk, openPlanBModal]);

  const handleStartJourney = async (payload: CreateJourneyPayload) => {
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
        err instanceof Error ? err.message : 'Could not start journey.'
      );
    } finally {
      setSubmittingJourney(false);
    }
  };

  const handleRunScenario = async (scenario: SimulatorScenario) => {
    if (!journey) return;
    setRunningScenario(scenario);
    setErrorMsg(null);
    const prevEvaluatedAt = risk?.evaluatedAt ?? '';
    let updatedFromBackend = false;

    try {
      await runSimulator({
        scenario,
        journeyId: journey.journeyId,
        trainNo: journey.legs[0]?.trainNo,
        serviceDate: journey.legs[0]?.serviceDate,
        steps: 8,
      });
      const [detail, alertList] = await Promise.all([
        getJourney(journey.journeyId),
        listJourneyAlerts(journey.journeyId),
      ]);
      setJourney(detail.journey);
      setAlerts(alertList);
      if (
        detail.latestRisk &&
        detail.latestRisk.evaluatedAt !== prevEvaluatedAt
      ) {
        setRisk(detail.latestRisk);
        persistSnapshot(detail.journey, detail.latestRisk, alternatives);
        updatedFromBackend = true;
      }
    } catch {
      // If remote/local simulator call fails, still update map/risk smoothly in demo overlay
    }

    if (!updatedFromBackend) {
      const simulatedRisk = buildSimulatedRiskOverlay(journey, risk, scenario);
      setRisk(simulatedRisk);
      persistSnapshot(journey, simulatedRisk, alternatives);
    }

    setRunningScenario(null);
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
      const updated = await getAlternatives(journey.journeyId);
      setAlternatives(updated);
      persistSnapshot(journey, risk, updated);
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
      const updated = await getAlternatives(journey.journeyId);
      setAlternatives(updated);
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
        err instanceof Error ? err.message : 'Could not create share link.'
      );
    } finally {
      setShareLoading(false);
    }
  };

  const openAlertsCount = alerts.filter((a) => {
    const st = a.state || a.status;
    return st === 'OPEN' || st === 'SEEN' || st === 'ESCALATED';
  }).length;

  const navItems: { id: AppRoute; label: string; count?: number }[] = [
    { id: 'home', label: t.nav.home },
    { id: 'journey', label: t.nav.journey },
    { id: 'alerts', label: t.nav.alerts, count: openAlertsCount },
    { id: 'settings', label: t.nav.settings },
  ];

  const transferHubCode = journey
    ? journey.legs.length >= 2
      ? (
          risk?.connectionStationCode ||
          journey.legs[0]?.toStationCode ||
          journey.legs[1]?.fromStationCode ||
          'BZA'
        ).toUpperCase()
      : (
          journey.legs[0]?.toStationCode ||
          journey.destinationStationCode ||
          'BZA'
        ).toUpperCase()
    : 'BZA';

  return (
    <div className="ct-app-shell">
      {/* Desktop Left Navigation Rail (220px) */}
      <aside className="ct-left-rail" aria-label="Sidebar navigation">
        <div className="ct-stack-lg">
          <div className="ct-brand-lockup">
            <BrandMark size={28} />
            <div className="ct-stack-xs">
              <span className="ct-wordmark">catch_train</span>
              <span className="ct-mono-sm ct-muted">{t.nav.railOps}</span>
            </div>
          </div>

          <nav className="ct-rail-nav" aria-label="Primary navigation">
            {navItems.map((item) => (
              <button
                key={item.id}
                type="button"
                className={`ct-rail-link ${route === item.id ? 'active' : ''}`}
                onClick={() => setRoute(item.id)}
              >
                <span>{item.label}</span>
                {item.count ? (
                  <span className="ct-badge-count">{item.count}</span>
                ) : null}
              </button>
            ))}
          </nav>
        </div>

        <div className="ct-rail-status">
          <div className="ct-card-head">
            <span className="ct-mono-sm ct-terracotta">{t.nav.corridor}</span>
            <span
              className="ct-dot"
              style={{
                backgroundColor:
                  risk && risk.survivalPercentage < 60 ? '#B53636' : '#236B4E',
              }}
              aria-hidden="true"
            />
          </div>
          <span className="ct-mono-md">
            {journey
              ? journey.title ||
                `${journey.originStationCode} → ${journey.destinationStationCode}`
              : t.nav.noActiveRoute}
          </span>
          <span className="ct-label-md ct-muted">
            {risk?.evaluatedAt
              ? `${risk.evaluatedAt.slice(11, 16)} UTC`
              : t.nav.readyForSetup}
          </span>
        </div>
      </aside>

      {/* Mobile Header */}
      <header className="ct-mobile-header">
        <div className="ct-row-wrap">
          <BrandMark size={22} />
          <span className="ct-wordmark">catch_train</span>
        </div>
        {journey ? (
          <span className="ct-pill ct-pill-terracotta ct-mono">
            {journey.originStationCode} → {journey.destinationStationCode}
          </span>
        ) : (
          <span className="ct-mono-sm ct-muted">{t.nav.timetable}</span>
        )}
      </header>

      {/* Fluid Main Workspace */}
      <main className="ct-main-workspace">
        <div className="ct-workspace-inner">
          {errorMsg && (
            <div className="ct-banner ct-banner-error ct-banner-split" role="alert">
              <span>{errorMsg}</span>
              <button
                type="button"
                className="ct-link-btn"
                onClick={() => setErrorMsg(null)}
              >
                {t.nav.dismiss}
              </button>
            </div>
          )}

          {route === 'home' && (
            <HomeView
              t={t}
              submitting={submittingJourney}
              onStartJourney={(payload) => void handleStartJourney(payload)}
            />
          )}

          {route === 'journey' && (
            <MyJourneyView
              t={t}
              journey={journey}
              risk={risk}
              alerts={alerts}
              ackingId={ackingId}
              cachedAt={offlineSnapshot?.cachedAt ?? null}
              onGoHome={() => setRoute('home')}
              onAcknowledgeAlert={(id) => void handleAckAlert(id)}
              onOpenPlanB={() => {
                if (journey) void openPlanBModal(journey.journeyId);
              }}
              onOpenStationAssist={() => setStationAssistOpen(true)}
              onOpenShare={() => void handleOpenShare()}
              onOpenOfflineCard={() => setOfflineCardOpen(true)}
            />
          )}

          {route === 'alerts' && (
            <AlertsView
              t={t}
              alerts={alerts}
              ackingId={ackingId}
              onAcknowledge={(id) => void handleAckAlert(id)}
              onOpenPlanB={() => {
                if (journey) void openPlanBModal(journey.journeyId);
              }}
            />
          )}

          {route === 'settings' && (
            <SettingsView
              t={t}
              preferences={preferences}
              onPreferencesChange={setPreferences}
            />
          )}
        </div>
      </main>

      {/* Mobile Persistent 4-Item Bottom Nav */}
      <nav className="ct-bottom-nav" aria-label="Mobile primary navigation">
        {navItems.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`ct-bottom-tab ${route === item.id ? 'active' : ''}`}
            onClick={() => setRoute(item.id)}
          >
            <span>{item.label}</span>
            {item.count ? (
              <span className="ct-badge-count">{item.count}</span>
            ) : null}
          </button>
        ))}
      </nav>

      {/* Collapsed Corner Sim Trigger */}
      <SimFab
        hasJourney={Boolean(journey)}
        runningScenario={runningScenario}
        onRunScenario={(sc) => void handleRunScenario(sc)}
      />

      {/* Contextual Modals */}
      <PlanBModal
        t={t}
        open={planBOpen}
        loading={planBLoading}
        alternatives={alternatives}
        selectedRedirectUrl={redirectUrl}
        busyPlanId={busyPlanId}
        onClose={() => setPlanBOpen(false)}
        onSelect={(pid) => void handleSelectAlt(pid)}
        onConfirmBooked={(pid) => void handleConfirmBooked(pid)}
      />

      <StationAssistModal
        t={t}
        open={stationAssistOpen}
        initialStationCode={transferHubCode}
        onClose={() => setStationAssistOpen(false)}
      />

      <JourneyCircleModal
        t={t}
        open={shareOpen}
        loading={shareLoading}
        share={shareData}
        preview={sharePreview}
        onClose={() => setShareOpen(false)}
      />

      <OfflineCardModal
        t={t}
        open={offlineCardOpen}
        snapshot={offlineSnapshot}
        onClose={() => setOfflineCardOpen(false)}
      />
    </div>
  );
};

export default App;
