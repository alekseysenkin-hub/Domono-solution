import { useCallback, useEffect, useState } from 'react'
import { getSettings } from './api'
import SettingsDialog from './components/SettingsDialog'
import Recordings from './screens/Recordings'
import RecordingScreen from './screens/RecordingScreen'
import { PROVIDER_LABEL, type BackendSettings } from './types'
import logo from '../../../resources/logo.png'

type View = { name: 'recordings' } | { name: 'recording'; id: string }

function App(): React.JSX.Element {
  const [view, setView] = useState<View>({ name: 'recordings' })
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settings, setSettings] = useState<BackendSettings | null>(null)

  const loadSettings = useCallback(() => {
    getSettings()
      .then(setSettings)
      .catch(() => setSettings(null))
  }, [])
  useEffect(loadSettings, [loadSettings])

  return (
    <div className="app">
      <header className="app__header">
        <div className="app__header-inner">
          <h1 className="brand">
            <img className="brand__logo" src={logo} alt="DOMONO" width={61} height={36} />
            <span className="brand__product">Incident Reports</span>
          </h1>
          <button className="btn btn--ghost" onClick={() => setSettingsOpen(true)}>
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" strokeWidth="2" />
              <path
                d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            Settings
          </button>
        </div>
      </header>
      {settings?.provider === 'fake' && (
        <div className="banner banner--warn">
          Demo mode: transcripts are placeholders and nothing is sent to an AI service.
        </div>
      )}
      {settings && settings.provider !== 'fake' && !settings.has_api_key && (
        <div className="banner banner--warn">
          No {PROVIDER_LABEL[settings.provider]} API key is set, so recordings cannot be
          transcribed.{' '}
          <button className="btn btn--link" onClick={() => setSettingsOpen(true)}>
            Open Settings
          </button>
        </div>
      )}
      <main className="app__main">
        {view.name === 'recordings' ? (
          <Recordings onOpen={(id) => setView({ name: 'recording', id })} />
        ) : (
          <RecordingScreen id={view.id} onBack={() => setView({ name: 'recordings' })} />
        )}
      </main>
      {settingsOpen && (
        <SettingsDialog
          onClose={(changed) => {
            setSettingsOpen(false)
            if (changed) loadSettings()
          }}
        />
      )}
    </div>
  )
}

export default App
