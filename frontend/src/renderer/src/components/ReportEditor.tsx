import { useCallback, useEffect, useState } from 'react'
import { errorMessage, mediaUrl, saveReport, type BackendInfo } from '../api'
import { formatDate } from '../format'
import {
  TIME_RE,
  timeToSeconds,
  type HighlightEdit,
  type KeyEvent,
  type Participant,
  type Recording,
  type Report,
  type ReportEdit
} from '../types'

interface Props {
  rec: Recording
  report: Report
  info: BackendInfo
  onDirtyChange: (dirty: boolean) => void
  /** Plays the video from a time; null when the recording can't be played. */
  onSeek: ((seconds: number) => void) | null
}

const editable = (r: Report): ReportEdit => ({
  incident_summary: r.incident_summary,
  key_events: r.key_events,
  participants: r.participants,
  video_highlights: r.video_highlights.map(({ frame, description }) => ({ frame, description })),
  transcript_text: r.transcript_text
})

function move<T>(list: T[], from: number, to: number): T[] {
  if (to < 0 || to >= list.length) return list
  const next = [...list]
  next.splice(to, 0, next.splice(from, 1)[0])
  return next
}

export default function ReportEditor({
  rec,
  report,
  info,
  onDirtyChange,
  onSeek
}: Props): React.JSX.Element {
  const [saved, setSaved] = useState(report)
  const [draft, setDraft] = useState<ReportEdit>(() => editable(report))
  const [busy, setBusy] = useState<'saving' | 'exporting' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [exported, setExported] = useState<string | null>(null)

  const dirty = JSON.stringify(draft) !== JSON.stringify(editable(saved))
  const badTimes = draft.key_events.some((e) => !TIME_RE.test(e.time.trim()))
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange])

  const update = (changes: Partial<ReportEdit>): void => {
    setDraft((d) => ({ ...d, ...changes }))
    setExported(null)
  }
  const setEvent = (i: number, changes: Partial<KeyEvent>): void =>
    update({ key_events: draft.key_events.map((e, j) => (j === i ? { ...e, ...changes } : e)) })
  const setHighlight = (i: number, changes: Partial<HighlightEdit>): void =>
    update({
      video_highlights: draft.video_highlights.map((h, j) => (j === i ? { ...h, ...changes } : h))
    })
  // Time and image of each highlight, which can't be edited.
  const highlightInfo = new Map(saved.video_highlights.map((h) => [h.frame, h]))
  const setParticipant = (i: number, changes: Partial<Participant>): void =>
    update({
      participants: draft.participants.map((p, j) => (j === i ? { ...p, ...changes } : p))
    })

  const save = useCallback(async (): Promise<Report | null> => {
    if (badTimes) {
      setError('Fix the highlighted event times (format 0:01:23) before saving.')
      return null
    }
    setBusy('saving')
    setError(null)
    try {
      const result = await saveReport(rec.id, draft)
      setSaved(result)
      setDraft(editable(result)) // normalized by the backend (trimmed times)
      return result
    } catch (e) {
      setError(`Save failed: ${errorMessage(e)}`)
      return null
    } finally {
      setBusy(null)
    }
  }, [badTimes, draft, rec.id])

  const exportPdf = async (): Promise<void> => {
    const current = dirty ? await save() : saved
    if (!current) return
    setBusy('exporting')
    setError(null)
    try {
      const { id, original_name, duration_s, imported_at } = rec
      const path = await window.api.exportPdf({
        recording: { id, original_name, duration_s, imported_at },
        report: current
      })
      if (path) setExported(path)
    } catch (e) {
      setError(`Export failed: ${errorMessage(e)}`)
    } finally {
      setBusy(null)
    }
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault()
        if (dirty && !busy) save()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [busy, dirty, save])

  return (
    <div className="editor">
      <div className="editor__bar">
        <span className={dirty ? 'editor__state editor__state--dirty' : 'editor__state muted'}>
          {busy === 'saving'
            ? 'Saving…'
            : dirty
              ? 'Unsaved changes'
              : saved.updated_at
                ? `Saved ${formatDate(saved.updated_at)}`
                : 'Not edited yet'}
        </span>
        <button className="btn" onClick={() => save()} disabled={!dirty || busy !== null}>
          Save
        </button>
        <button className="btn btn--primary" onClick={exportPdf} disabled={busy !== null}>
          {busy === 'exporting' ? 'Exporting…' : 'Export PDF'}
        </button>
      </div>

      {error && <div className="alert alert--error">{error}</div>}
      {exported && (
        <div className="alert alert--ok">
          Exported to {exported}{' '}
          <button className="btn btn--link" onClick={() => window.api.openLastExport()}>
            Open
          </button>
        </div>
      )}

      <div className="alert alert--warn">
        AI-generated draft: review it against the recording and correct it before exporting.
        {saved.generated_by === 'fake' && ' (Demo mode: no AI was used.)'}
      </div>

      <section className="report-section">
        <h3>
          <label htmlFor="summary">Incident summary</label>
        </h3>
        <textarea
          id="summary"
          className="field"
          value={draft.incident_summary}
          onChange={(e) => update({ incident_summary: e.target.value })}
        />
      </section>

      <section className="report-section">
        <h3>Key events</h3>
        {draft.key_events.map((ev, i) => {
          const bad = !TIME_RE.test(ev.time.trim())
          return (
            <div className="row" key={i}>
              <input
                className={`input input--time${bad ? ' input--invalid' : ''}`}
                aria-label={`Time of event ${i + 1}`}
                aria-invalid={bad}
                placeholder="0:00:00"
                value={ev.time}
                onChange={(e) => setEvent(i, { time: e.target.value })}
              />
              {onSeek && (
                <button
                  className="icon-btn"
                  aria-label={`Play the video from event ${i + 1}`}
                  title="Play the video from here"
                  disabled={bad}
                  onClick={() => onSeek(timeToSeconds(ev.time))}
                >
                  ▶
                </button>
              )}
              <textarea
                className="field"
                aria-label={`Description of event ${i + 1}`}
                value={ev.description}
                onChange={(e) => setEvent(i, { description: e.target.value })}
              />
              <RowButtons
                what={`event ${i + 1}`}
                onUp={() => update({ key_events: move(draft.key_events, i, i - 1) })}
                onDown={() => update({ key_events: move(draft.key_events, i, i + 1) })}
                onRemove={() => update({ key_events: draft.key_events.filter((_, j) => j !== i) })}
              />
            </div>
          )
        })}
        <div className="section-actions">
          <button
            className="btn btn--link"
            onClick={() =>
              update({ key_events: [...draft.key_events, { time: '', description: '' }] })
            }
          >
            + Add event
          </button>
          <button
            className="btn btn--link"
            disabled={badTimes}
            onClick={() =>
              update({
                key_events: [...draft.key_events].sort(
                  (a, b) => timeToSeconds(a.time) - timeToSeconds(b.time)
                )
              })
            }
          >
            Sort by time
          </button>
        </div>
      </section>

      <section className="report-section">
        <h3>Key video highlights</h3>
        {draft.video_highlights.length === 0 ? (
          <p className="muted">No video highlights for this recording.</p>
        ) : (
          draft.video_highlights.map((h, i) => {
            const hl = highlightInfo.get(h.frame)
            return (
              <div className="row highlight-row" key={h.frame}>
                <button
                  className="highlight-thumb"
                  title={onSeek ? 'Play the video from here' : undefined}
                  disabled={!onSeek || !hl}
                  onClick={() => hl && onSeek?.(hl.time_s)}
                >
                  <img
                    src={mediaUrl(info, `/recordings/${rec.id}/frames/${h.frame}`)}
                    alt={`Video frame at ${hl?.time ?? ''}`}
                  />
                  <span className="highlight-thumb__time">{hl?.time}</span>
                </button>
                <textarea
                  className="field"
                  aria-label={`Description of video highlight ${i + 1}`}
                  value={h.description}
                  onChange={(e) => setHighlight(i, { description: e.target.value })}
                />
                <div className="row__buttons">
                  <button
                    className="icon-btn icon-btn--danger"
                    aria-label={`Remove video highlight ${i + 1}`}
                    onClick={() =>
                      update({
                        video_highlights: draft.video_highlights.filter((_, j) => j !== i)
                      })
                    }
                  >
                    ✕
                  </button>
                </div>
              </div>
            )
          })
        )}
        {draft.video_highlights.length < saved.video_highlights.length && (
          <p className="muted hint">Removed highlights are deleted when you save.</p>
        )}
      </section>

      <section className="report-section">
        <h3>Participants</h3>
        {draft.participants.map((p, i) => (
          <div className="row" key={i}>
            <input
              className="input input--who"
              aria-label={`Name or role of participant ${i + 1}`}
              placeholder="Name or role"
              value={p.name_or_role}
              onChange={(e) => setParticipant(i, { name_or_role: e.target.value })}
            />
            <textarea
              className="field"
              aria-label={`Description of participant ${i + 1}`}
              value={p.description}
              onChange={(e) => setParticipant(i, { description: e.target.value })}
            />
            <RowButtons
              what={`participant ${i + 1}`}
              onUp={() => update({ participants: move(draft.participants, i, i - 1) })}
              onDown={() => update({ participants: move(draft.participants, i, i + 1) })}
              onRemove={() =>
                update({ participants: draft.participants.filter((_, j) => j !== i) })
              }
            />
          </div>
        ))}
        <div className="section-actions">
          <button
            className="btn btn--link"
            onClick={() =>
              update({
                participants: [...draft.participants, { name_or_role: '', description: '' }]
              })
            }
          >
            + Add participant
          </button>
        </div>
      </section>

      <section className="report-section">
        <h3>
          <label htmlFor="transcript-text">Transcript</label>
        </h3>
        <p className="muted hint">
          Corrections here change the report only; the original transcript stays as recognized.
        </p>
        <textarea
          id="transcript-text"
          className="field field--transcript"
          value={draft.transcript_text}
          onChange={(e) => update({ transcript_text: e.target.value })}
        />
      </section>

      <p className="muted">
        Drafted {formatDate(saved.created_at)} by {saved.generated_by}
      </p>
    </div>
  )
}

function RowButtons(props: {
  what: string
  onUp: () => void
  onDown: () => void
  onRemove: () => void
}): React.JSX.Element {
  return (
    <div className="row__buttons">
      <button className="icon-btn" aria-label={`Move ${props.what} up`} onClick={props.onUp}>
        ↑
      </button>
      <button className="icon-btn" aria-label={`Move ${props.what} down`} onClick={props.onDown}>
        ↓
      </button>
      <button
        className="icon-btn icon-btn--danger"
        aria-label={`Remove ${props.what}`}
        onClick={props.onRemove}
      >
        ✕
      </button>
    </div>
  )
}
