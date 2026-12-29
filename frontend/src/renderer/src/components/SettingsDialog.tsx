import { useEffect, useState } from 'react'
import { errorMessage, getSettings, saveSettings } from '../api'
import OpenRouterUsage from './OpenRouterUsage'
import {
  PROVIDER_LABEL,
  type BackendSettings,
  type CloudProvider,
  type ModelOption,
  type UserSettings
} from '../types'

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
  const [switching, setSwitching] = useState(false)
  const [tab, setTab] = useState<'settings' | 'usage'>('settings')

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

  /** Saved at once (alone: other unsaved changes stay unsaved), so the key below matches it. */
  const chooseProvider = async (provider: CloudProvider): Promise<void> => {
    if (!backend || !prefs || provider === backend.cloud_provider) return
    setSwitching(true)
    setPrefsError(null)
    try {
      const s = await saveSettings({ ...pickPrefs(backend), cloud_provider: provider })
      setBackend(s)
      setPrefs({ ...prefs, cloud_provider: s.cloud_provider })
      setKey('')
      setError(null)
      setChanged(true)
    } catch (e) {
      setPrefsError(errorMessage(e))
    } finally {
      setSwitching(false)
    }
  }

  const provider = backend?.cloud_provider ?? 'openai'
  const label = PROVIDER_LABEL[provider]
  const keyStatus = status?.keys[provider]
  const keyPrefix = provider === 'openrouter' ? 'sk-or-' : 'sk-'

  const save = async (value: string | null): Promise<void> => {
    setSaving(true)
    setError(null)
    try {
      setStatus(await window.api.setApiKey(provider, value))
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
        <div className="modal__tabs">
          <div className="tabs" role="tablist">
            {(
              [
                ['settings', 'Settings'],
                ['usage', 'OpenRouter usage']
              ] as const
            ).map(([id, title]) => (
              <button
                key={id}
                role="tab"
                aria-selected={tab === id}
                className={`tab${tab === id ? ' tab--active' : ''}`}
                onClick={() => setTab(id)}
              >
                {title}
              </button>
            ))}
          </div>
        </div>
        <div className="modal__body">
          {tab === 'usage' ? (
            <OpenRouterUsage hasKey={status?.keys.openrouter.hasKey ?? false} />
          ) : (
            <>
              <h3>AI provider</h3>
              {backend ? (
                <>
                  <div className="tabs tabs--choice" role="radiogroup" aria-label="AI provider">
                    {(Object.keys(PROVIDER_LABEL) as CloudProvider[]).map((p) => (
                      <button
                        key={p}
                        type="button"
                        role="radio"
                        aria-checked={provider === p}
                        className={`tab${provider === p ? ' tab--active' : ''}`}
                        disabled={switching}
                        onClick={() => chooseProvider(p)}
                      >
                        {PROVIDER_LABEL[p]}
                      </button>
                    ))}
                  </div>
                  <p className="muted hint">
                    {provider === 'openrouter'
                      ? "Requests go to OpenRouter (openrouter.ai), which passes them on to OpenAI's models. " +
                        'It is asked to use only providers that do not store or train on the data.'
                      : 'Requests go straight to the OpenAI API.'}
                    {backend.provider === 'fake' && ' Demo mode is on, so nothing is sent for now.'}
                  </p>
                </>
              ) : (
                !prefsError && <p className="muted">Loading…</p>
              )}

              <h3>{label} API key</h3>
              <p className="muted">
                Used to transcribe the audio, analyze the video and generate reports. Only the audio
                track and, with video analysis on, still frames of the video are sent to {label},
                over an encrypted connection; the video itself is never uploaded. The key is stored
                encrypted for your Windows account.
              </p>
              <p>
                Current key:{' '}
                {keyStatus === undefined ? (
                  '…'
                ) : keyStatus.hasKey ? (
                  <code>
                    {keyPrefix}…{keyStatus.hint}
                  </code>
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
                  placeholder={`${keyPrefix}...`}
                  aria-label={`${label} API key`}
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                />
                <button className="btn btn--primary" type="submit" disabled={saving || !key.trim()}>
                  Save key
                </button>
                {keyStatus?.hasKey && (
                  <button
                    className="btn"
                    type="button"
                    disabled={saving}
                    onClick={() => save(null)}
                  >
                    Remove
                  </button>
                )}
              </form>
              {status && !status.canEncrypt && (
                <p className="error-text">
                  Secure storage is unavailable, so a key cannot be saved.
                </p>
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
                    Add key video highlights to reports (sends still frames of the video to {label})
                  </label>
                  <p className="muted hint">
                    About one frame every 5 seconds, reduced to 768 pixels, and fewer where nothing
                    changes. Turn this off to send audio only.
                  </p>

                  <h3>Models</h3>
                  {provider === 'openrouter' && (
                    <p className="muted hint">
                      OpenRouter is sent the same models as <code>openai/&lt;model id&gt;</code>. To
                      use another vendor&apos;s model, choose &ldquo;Other model…&rdquo; and type
                      its full OpenRouter id, such as <code>vendor/model</code>.
                    </p>
                  )}
                  <ModelSelect
                    label="Transcription"
                    value={prefs.transcription_model}
                    options={backend.models.transcription}
                    onChange={(v) => setPref({ transcription_model: v })}
                  />
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={prefs.alignment_enabled}
                      onChange={(e) => setPref({ alignment_enabled: e.target.checked })}
                    />
                    Find exact timestamps on this computer (WhisperX alignment)
                  </label>
                  <p className="muted hint">
                    For transcription models that return text only, such as gpt-transcribe. Runs on
                    this computer and sends nothing; it takes roughly 5 to 15 minutes per hour of
                    speech, depending on the processor. Off: times are estimated to within about 30
                    seconds.
                  </p>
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
            </>
          )}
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
  cloud_provider: s.cloud_provider,
  transcription_model: s.transcription_model,
  report_model: s.report_model,
  video_model: s.video_model,
  video_analysis_enabled: s.video_analysis_enabled,
  alignment_enabled: s.alignment_enabled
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
