import { useCallback, useEffect, useState } from 'react'
import { deleteRecording, importRecording, listRecordings, processRecording } from '../api'
import { formatBytes, formatDate, formatDuration } from '../format'
import { ACTIVE, HAS_TRANSCRIPT, STATUS_LABEL, type Recording } from '../types'

interface Props {
  onOpen: (id: string) => void
}

export default function Recordings({ onOpen }: Props): React.JSX.Element {
  const [recordings, setRecordings] = useState<Recording[]>([])
  const [errors, setErrors] = useState<string[]>([])
  const [dragOver, setDragOver] = useState(false)

  const refresh = useCallback(async () => {
    try {
      setRecordings(await listRecordings())
    } catch (e) {
      setErrors([`Could not load recordings: ${(e as Error).message}`])
    }
  }, [])

  const busy = recordings.some((r) => ACTIVE.includes(r.status))
  useEffect(() => {
    // Poll faster while something is processing. Each tick waits for the previous request.
    let timer: ReturnType<typeof setTimeout>
    let stopped = false
    const tick = async (): Promise<void> => {
      await refresh()
      if (!stopped) timer = setTimeout(tick, busy ? 1000 : 5000)
    }
    timer = setTimeout(tick, 0)
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [refresh, busy])

  const importPaths = async (paths: string[]): Promise<void> => {
    const failures: string[] = []
    for (const path of paths) {
      try {
        await importRecording(path)
      } catch (e) {
        failures.push(`${path.split(/[\\/]/).pop()}: ${(e as Error).message}`)
      }
    }
    setErrors(failures)
    refresh()
  }

  const onDrop = (e: React.DragEvent): void => {
    e.preventDefault()
    setDragOver(false)
    const paths = Array.from(e.dataTransfer.files)
      .map((f) => window.api.pathForFile(f))
      .filter(Boolean)
    if (paths.length) importPaths(paths)
  }

  const onDelete = async (rec: Recording): Promise<void> => {
    if (!confirm(`Delete "${rec.original_name}" and all its data from this computer?`)) return
    try {
      await deleteRecording(rec.id)
    } catch (e) {
      setErrors([`Delete failed: ${(e as Error).message}`])
    }
    refresh()
  }

  const onRetry = async (rec: Recording): Promise<void> => {
    try {
      await processRecording(rec.id)
    } catch (e) {
      setErrors([`Retry failed: ${(e as Error).message}`])
    }
    refresh()
  }

  return (
    <section>
      <div
        className={`dropzone${dragOver ? ' dropzone--over' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDragOver(true)
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={onDrop}
      >
        <span className="dropzone__icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="26" height="26">
            <path
              d="M12 15V4m0 0L7.5 8.5M12 4l4.5 4.5M4 14v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </span>
        <p className="dropzone__title">Drag recordings from the camera drive here</p>
        <p className="muted">or</p>
        <button
          className="btn btn--primary"
          onClick={async () => importPaths(await window.api.openVideos())}
        >
          Browse…
        </button>
      </div>

      {errors.length > 0 && (
        <div className="alert alert--error" role="alert">
          {errors.map((msg) => (
            <div key={msg}>{msg}</div>
          ))}
          <button className="btn btn--link" onClick={() => setErrors([])}>
            Dismiss
          </button>
        </div>
      )}

      <h2 className="section-title">
        Recordings
        {recordings.length > 0 && <span className="count">{recordings.length}</span>}
      </h2>
      {recordings.length === 0 ? (
        <p className="muted empty">No recordings imported yet.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>File</th>
              <th>Duration</th>
              <th>Size</th>
              <th>Imported</th>
              <th>Status</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {recordings.map((rec) => (
              <tr key={rec.id}>
                <td title={rec.source_path}>
                  {HAS_TRANSCRIPT.includes(rec.status) ? (
                    <button className="btn btn--link" onClick={() => onOpen(rec.id)}>
                      {rec.original_name}
                    </button>
                  ) : (
                    rec.original_name
                  )}
                </td>
                <td>{formatDuration(rec.duration_s)}</td>
                <td>{formatBytes(rec.size_bytes)}</td>
                <td>{formatDate(rec.imported_at)}</td>
                <td>
                  <span className={`badge badge--${rec.status}`}>{STATUS_LABEL[rec.status]}</span>
                  {ACTIVE.includes(rec.status) && (
                    <progress className="progress" value={rec.progress} max={1} />
                  )}
                  {rec.error && <div className="error-text">{rec.error}</div>}
                </td>
                <td className="actions">
                  {HAS_TRANSCRIPT.includes(rec.status) && (
                    <button className="btn btn--link" onClick={() => onOpen(rec.id)}>
                      Open
                    </button>
                  )}
                  {rec.status === 'failed' && (
                    <button className="btn btn--link" onClick={() => onRetry(rec)}>
                      Retry
                    </button>
                  )}
                  <button className="btn btn--link btn--danger" onClick={() => onDelete(rec)}>
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}
