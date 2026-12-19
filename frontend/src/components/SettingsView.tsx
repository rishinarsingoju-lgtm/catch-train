import React, { useState } from 'react';
import { updateUserPreferences } from '../api';
import type { UserPreferences } from '../types';

interface SettingsViewProps {
  preferences: UserPreferences;
  onPreferencesChange: (updated: UserPreferences) => void;
}

export const SettingsView: React.FC<SettingsViewProps> = ({
  preferences,
  onPreferencesChange,
}) => {
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const persistUpdate = async (patch: Partial<UserPreferences>) => {
    const optimistic = { ...preferences, ...patch };
    onPreferencesChange(optimistic);
    setSaving(true);
    setStatusMsg(null);
    setErrorMsg(null);

    try {
      const saved = await updateUserPreferences(optimistic);
      onPreferencesChange(saved);
      setStatusMsg('Preferences saved.');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Unable to save preferences.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="stack">
      <div className="page-head">
        <span className="eyebrow">PASSENGER PREFERENCES</span>
        <h1 className="page-title">Settings</h1>
      </div>

      <div className="timetable-card">
        <div className="setting-row">
          <div>
            <div className="setting-title">Alert Language</div>
            <div className="setting-sub">
              Wording for delay advisories and connection alerts
            </div>
          </div>
          <div className="segmented-mini">
            <button
              type="button"
              className={`mini-btn ${preferences.language === 'en' ? 'active' : ''}`}
              disabled={saving}
              onClick={() => void persistUpdate({ language: 'en' })}
            >
              English
            </button>
            <button
              type="button"
              className={`mini-btn ${preferences.language === 'hi' ? 'active' : ''}`}
              disabled={saving}
              onClick={() => void persistUpdate({ language: 'hi' })}
            >
              हिन्दी
            </button>
          </div>
        </div>

        <label className="setting-row setting-toggle">
          <div>
            <div className="setting-title">Battery Saver</div>
            <div className="setting-sub">
              Reduce background refresh cadence during long fog delays
            </div>
          </div>
          <input
            type="checkbox"
            checked={preferences.batterySaver}
            disabled={saving}
            onChange={(e) => void persistUpdate({ batterySaver: e.target.checked })}
          />
        </label>

        <label className="setting-row setting-toggle">
          <div>
            <div className="setting-title">Foreground GPS Consent</div>
            <div className="setting-sub">
              Allow consented foreground location updates when rail feeds pause
            </div>
          </div>
          <input
            type="checkbox"
            checked={preferences.gpsConsent}
            disabled={saving}
            onChange={(e) => void persistUpdate({ gpsConsent: e.target.checked })}
          />
        </label>
      </div>

      {statusMsg && <div className="ok-banner">{statusMsg}</div>}
      {errorMsg && <div className="error-banner">{errorMsg}</div>}
    </div>
  );
};
