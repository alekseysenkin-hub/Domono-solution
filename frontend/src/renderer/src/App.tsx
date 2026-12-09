import { useCallback, useEffect, useState } from 'react'
import { getSettings } from './api'
import SettingsDialog from './components/SettingsDialog'
import Recordings from './screens/Recordings'
import RecordingScreen from './screens/RecordingScreen'
import type { BackendSettings } from './types'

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
        <h1>DOMONO Incident Reports</h1>
        <button className="btn" onClick={() => setSettingsOpen(true)}>
          Settings
        </button>
      </header>
      {settings?.provider === 'fake' && (
        <div className="banner banner--warn">
          Demo mode: transcripts are placeholders and nothing is sent to OpenAI.
        </div>
      )}
      {settings?.provider === 'openai' && !settings.has_api_key && (
        <div className="banner banner--warn">
          No OpenAI API key is set, so recordings cannot be transcribed.{' '}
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
