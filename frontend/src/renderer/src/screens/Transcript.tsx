import { useEffect, useState } from 'react'
import { getRecording, getTranscript } from '../api'
import { formatDuration } from '../format'
import { ACTIVE, STATUS_LABEL, type Recording, type Transcript } from '../types'

interface Props {
  id: string
  onBack: () => void
}

export default function TranscriptScreen({ id, onBack }: Props): React.JSX.Element {
  const [rec, setRec] = useState<Recording | null>(null)
  const [transcript, setTranscript] = useState<Transcript | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    // Follow the recording while it is processing, then load the transcript once.
    let timer: ReturnType<typeof setTimeout>
    let stopped = false
    const tick = async (): Promise<void> => {
      try {
        const r = await getRecording(id)
        if (stopped) return
        setRec(r)
        if (r.status === 'transcribed') {
          setTranscript(await getTranscript(id))
          return
        }
        if (ACTIVE.includes(r.status)) timer = setTimeout(tick, 1000)
      } catch (e) {
        if (!stopped) setError((e as Error).message)
      }
    }
    tick()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [id])

  return (
    <section>
      <div className="toolbar">
        <button className="btn" onClick={onBack}>
          ← Recordings
        </button>
        <h2 className="toolbar__title">{rec?.original_name ?? 'Recording'}</h2>
        {rec && <span className="muted">{formatDuration(rec.duration_s)}</span>}
      </div>

      {error && <div className="alert alert--error">{error}</div>}

      {rec && !transcript && (
        <div className="panel">
          <span className={`badge badge--${rec.status}`}>{STATUS_LABEL[rec.status]}</span>
          {ACTIVE.includes(rec.status) && (
            <progress className="progress" value={rec.progress} max={1} />
          )}
          {rec.error && <div className="error-text">{rec.error}</div>}
          {rec.status === 'failed' && <p className="muted">Go back to the list to retry.</p>}
        </div>
      )}

      {transcript && (
        <>
          {transcript.provider === 'fake' && (
            <div className="alert alert--warn">
              Demo transcript: no speech recognition was run. Set an OpenAI API key and retry to get
              the real transcript.
            </div>
          )}
          {transcript.segments.length === 0 ? (
            <p className="muted">No speech was detected in this recording.</p>
          ) : (
            <ol className="transcript">
              {transcript.segments.map((s, i) => (
                <li key={i} className="transcript__row">
                  <span className="transcript__time">{formatDuration(s.start)}</span>
                  <span>{s.text}</span>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </section>
  )
}
