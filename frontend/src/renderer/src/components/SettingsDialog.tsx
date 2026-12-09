import { useEffect, useState } from 'react'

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

  useEffect(() => {
    window.api.apiKeyStatus().then(setStatus)
  }, [])

  const save = async (value: string | null): Promise<void> => {
    setSaving(true)
    setError(null)
    try {
      setStatus(await window.api.setApiKey(value))
      setKey('')
      setChanged(true)
    } catch (e) {
      setError(
        (e as Error).message.replace(/^Error invoking remote method '[^']+': (Error: )?/, '')
      )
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

        <h3>OpenAI API key</h3>
        <p className="muted">
          Used to transcribe the audio and generate reports. Only the audio track is sent to OpenAI,
          over an encrypted connection. The key is stored encrypted for your Windows account.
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

        <div className="modal__footer">
          <button className="btn" onClick={() => onClose(changed)}>
            Close
          </button>
        </div>
      </div>
    </div>
  )
}
