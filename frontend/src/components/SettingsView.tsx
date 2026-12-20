import React, { useState } from 'react';
import { updateUserPreferences } from '../api';
import type { Translations } from '../i18n';
import type { UserPreferences } from '../types';

interface SettingsViewProps {
  t: Translations;
  preferences: UserPreferences;
  onPreferencesChange: (updated: UserPreferences) => void;
}

export const SettingsView: React.FC<SettingsViewProps> = ({
  t,
  preferences,
  onPreferencesChange,
}) => {
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const persistUpdate = async (
    patch: Partial<UserPreferences>,
    showBanner = true
  ) => {
    const optimistic = { ...preferences, ...patch };
    onPreferencesChange(optimistic);
    setSaving(true);
    setStatusMsg(null);
    setErrorMsg(null);

    try {
      const saved = await updateUserPreferences(optimistic);
      onPreferencesChange(saved);
      if (showBanner) {
        setStatusMsg(t.settings.savedBanner);
      }
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : 'Unable to save preferences.'
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="ct-stack-md">
      <header className="ct-page-header">
        <h1 className="ct-title-lg">{t.settings.title}</h1>
        <p className="ct-body-md ct-muted">{t.settings.subtitle}</p>
      </header>

      <section className="ct-card ct-stack-sm">
        <h2 className="ct-title-md">{t.settings.languageTitle}</h2>
        <div className="ct-form-grid-2">
          <button
            type="button"
            className={`ct-btn ${
              preferences.language === 'en' ? 'ct-btn-primary' : 'ct-btn-secondary'
            }`}
            disabled={saving}
            onClick={() => void persistUpdate({ language: 'en' }, false)}
          >
            English
          </button>
          <button
            type="button"
            className={`ct-btn ${
              preferences.language === 'hi' ? 'ct-btn-primary' : 'ct-btn-secondary'
            }`}
            disabled={saving}
            onClick={() => void persistUpdate({ language: 'hi' }, false)}
          >
            हिन्दी (Hindi)
          </button>
        </div>
      </section>

      <section className="ct-card ct-stack-sm">
        <h2 className="ct-title-md">{t.settings.powerTitle}</h2>

        <label className="ct-setting-row">
          <div className="ct-stack-xs">
            <span className="ct-label-lg">{t.settings.batteryTitle}</span>
            <span className="ct-body-md ct-muted">{t.settings.batteryDesc}</span>
          </div>
          <input
            type="checkbox"
            checked={preferences.batterySaver}
            disabled={saving}
            onChange={(e) => void persistUpdate({ batterySaver: e.target.checked })}
          />
        </label>

        <div className="ct-divider" />

        <label className="ct-setting-row">
          <div className="ct-stack-xs">
            <span className="ct-label-lg">{t.settings.gpsTitle}</span>
            <span className="ct-body-md ct-muted">{t.settings.gpsDesc}</span>
          </div>
          <input
            type="checkbox"
            checked={preferences.gpsConsent}
            disabled={saving}
            onChange={(e) => void persistUpdate({ gpsConsent: e.target.checked })}
          />
        </label>
      </section>

      <section className="ct-card ct-stack-sm">
        <h2 className="ct-title-md">{t.settings.notificationsTitle}</h2>

        <label className="ct-setting-row">
          <span className="ct-body-md">{t.settings.highRiskAlertsLabel}</span>
          <input
            type="checkbox"
            checked={preferences.notificationsEnabled}
            disabled={saving}
            onChange={(e) =>
              void persistUpdate({ notificationsEnabled: e.target.checked })
            }
          />
        </label>
      </section>

      {statusMsg && <div className="ct-banner ct-banner-success">{statusMsg}</div>}
      {errorMsg && <div className="ct-banner ct-banner-error">{errorMsg}</div>}
    </div>
  );
};
