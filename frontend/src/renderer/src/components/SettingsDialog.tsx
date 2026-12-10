import { useEffect, useState } from 'react'
import { errorMessage, getSettings, saveSettings } from '../api'
import type { BackendSettings, ModelOption, UserSettings } from '../types'

type KeyStatus = Awaited<ReturnType<typeof window.api.apiKeyStatus>>

interface Props {
  onClose: (changed: boolean) => void
}

export default function SettingsDialog({ onClose }: Props): React.JSX.Element {
  const [status, setStatus] = useState<KeyStatus | null>(null)
  const [key, setKey] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [changed, setChanged] = useState(false)
  const [backend, setBackend] = useState<BackendSettings | null>(null)
  const [prefs, setPrefs] = useState<UserSettings | null>(null)
  const [prefsState, setPrefsState] = useState<'idle' | 'saving' | 'saved'>('idle')
  const [prefsError, setPrefsError] = useState<string | null>(null)

  useEffect(() => {
    window.api.apiKeyStatus().then(setStatus)
    getSettings()
      .then((s) => {
        setBackend(s)
        setPrefs(pickPrefs(s))
      })
      .catch((e) => setPrefsError(errorMessage(e)))
  }, [])

  const prefsDirty =
    backend !== null &&
    prefs !== null &&
    JSON.stringify(prefs) !== JSON.stringify(pickPrefs(backend))
  const setPref = (changes: Partial<UserSettings>): void => {
    setPrefs((p) => (p ? { ...p, ...changes } : p))
    setPrefsState('idle')
  }

  const savePrefs = async (): Promise<void> => {
    if (!prefs) return
    setPrefsState('saving')
    setPrefsError(null)
    try {
      const s = await saveSettings(prefs)
      setBackend(s)
      setPrefs(pickPrefs(s))
      setPrefsState('saved')
      setChanged(true)
    } catch (e) {
      setPrefsError(errorMessage(e))
      setPrefsState('idle')
    }
  }

  const save = async (value: string | null): Promise<void> => {
    setSaving(true)
    setError(null)
    try {
      setStatus(await window.api.setApiKey(value))
      setKey('')
      setChanged(true)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={() => onClose(changed)}>
      <div
        className="modal"
        role="dialog"
        aria-labelledby="settings-title"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <h2 id="settings-title">Settings</h2>
        <div className="modal__body">
          <h3>OpenAI API key</h3>
          <p className="muted">
            Used to transcribe the audio, analyze the video and generate reports. Only the audio
            track and, with video analysis on, still frames of the video are sent to OpenAI, over an
            encrypted connection; the video itself is never uploaded. The key is stored encrypted
            for your Windows account.
          </p>
          <p>
            Current key:{' '}
            {status === null ? (
              '…'
            ) : status.hasKey ? (
              <code>sk-…{status.hint}</code>
            ) : (
              <em>not set</em>
            )}
          </p>
          <form
            className="form-row"
            onSubmit={(e) => {
              e.preventDefault()
              if (key.trim()) save(key)
            }}
          >
            <input
              className="input"
              type="password"
              autoComplete="off"
              spellCheck={false}
              placeholder="sk-..."
              aria-label="OpenAI API key"
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
            <button className="btn btn--primary" type="submit" disabled={saving || !key.trim()}>
              Save key
            </button>
            {status?.hasKey && (
              <button className="btn" type="button" disabled={saving} onClick={() => save(null)}>
                Remove
              </button>
            )}
          </form>
          {status && !status.canEncrypt && (
            <p className="error-text">Secure storage is unavailable, so a key cannot be saved.</p>
          )}
          {error && <p className="error-text">{error}</p>}

          <h3>Video analysis</h3>
          {prefs && backend ? (
            <>
              <label className="check">
                <input
                  type="checkbox"
                  checked={prefs.video_analysis_enabled}
                  onChange={(e) => setPref({ video_analysis_enabled: e.target.checked })}
                />
                Add key video highlights to reports (sends still frames of the video to OpenAI)
              </label>
              <p className="muted hint">
                About one frame every 5 seconds, reduced to 768 pixels, and fewer where nothing
                changes. Turn this off to send audio only.
              </p>

              <h3>Models</h3>
              <ModelSelect
                label="Transcription"
                value={prefs.transcription_model}
                options={backend.models.transcription}
                onChange={(v) => setPref({ transcription_model: v })}
              />
              <ModelSelect
                label="Report"
                value={prefs.report_model}
                options={backend.models.report}
                onChange={(v) => setPref({ report_model: v })}
              />
              <ModelSelect
                label="Video analysis"
                value={prefs.video_model}
                options={backend.models.video}
                onChange={(v) => setPref({ video_model: v })}
              />
              <div className="form-row">
                <button
                  className="btn btn--primary"
                  disabled={!prefsDirty || prefsState === 'saving'}
                  onClick={savePrefs}
                >
                  Save settings
                </button>
                <span className="muted">
                  {prefsState === 'saved'
                    ? 'Saved. Applies to recordings processed from now on.'
                    : prefsDirty
                      ? 'Unsaved changes'
                      : ''}
                </span>
              </div>
            </>
          ) : (
            !prefsError && <p className="muted">Loading…</p>
          )}
          {prefsError && <p className="error-text">{prefsError}</p>}
        </div>
        <div className="modal__footer">
          <button className="btn" onClick={() => onClose(changed)}>
            Close
          </button>
        </div>
      </div>
    </div>
  )
}

const pickPrefs = (s: UserSettings): UserSettings => ({
  transcription_model: s.transcription_model,
  report_model: s.report_model,
  video_model: s.video_model,
  video_analysis_enabled: s.video_analysis_enabled
})

const CUSTOM = '__custom__'

/** A model from the list, or any model id typed in. */
function ModelSelect(props: {
  label: string
  value: string
  options: ModelOption[]
  onChange: (value: string) => void
}): React.JSX.Element {
  const known = props.options.find((o) => o.id === props.value)
  const [custom, setCustom] = useState(!known)
  const id = `model-${props.label.toLowerCase().replace(/\W+/g, '-')}`
  return (
    <div className="model-select">
      <label htmlFor={id}>{props.label}</label>
      <div className="form-row">
        <select
          id={id}
          className="input"
          value={custom ? CUSTOM : props.value}
          onChange={(e) => {
            if (e.target.value === CUSTOM) {
              setCustom(true)
            } else {
              setCustom(false)
              props.onChange(e.target.value)
            }
          }}
        >
          {props.options.map((o) => (
            <option key={o.id} value={o.id}>
              {o.label} ({o.id})
            </option>
          ))}
          <option value={CUSTOM}>Other model…</option>
        </select>
        {custom && (
          <input
            className="input"
            aria-label={`${props.label} model id`}
            placeholder="model id"
            spellCheck={false}
            value={props.value}
            onChange={(e) => props.onChange(e.target.value.trim())}
          />
        )}
      </div>
      {!custom && known?.note && <p className="muted hint">{known.note}</p>}
    </div>
  )
}
