import { useCallback, useEffect, useRef, useState } from 'react'
import { backendInfo, getRecording, getReport, getTranscript, type BackendInfo } from '../api'
import ReportEditor from '../components/ReportEditor'
import TranscriptView from '../components/TranscriptView'
import VideoPanel from '../components/VideoPanel'
import { formatDuration } from '../format'
import { ACTIVE, STATUS_LABEL, type Recording, type Report, type Transcript } from '../types'

interface Props {
  id: string
  onBack: () => void
}

type Tab = 'report' | 'transcript' | 'video'

const TAB_LABEL: Record<Tab, string> = {
  report: 'Report',
  transcript: 'Transcript',
  video: 'Video'
}

export default function RecordingScreen({ id, onBack }: Props): React.JSX.Element {
  const [rec, setRec] = useState<Recording | null>(null)
  const [transcript, setTranscript] = useState<Transcript | null>(null)
  const [report, setReport] = useState<Report | null>(null)
  const [tab, setTab] = useState<Tab | null>(null) // null: pick by what's available
  const [error, setError] = useState<string | null>(null)
  const [dirty, setDirty] = useState(false)
  const [info, setInfo] = useState<BackendInfo | null>(null)
  const videoRef = useRef<HTMLVideoElement>(null)

  useEffect(() => {
    backendInfo().then(setInfo)
  }, [])

  const showTab = (t: Tab): void => {
    if (t !== 'video') videoRef.current?.pause()
    setTab(t)
  }

  /** Jump to a moment of the recording in the Video tab. */
  const seek = useCallback((seconds: number): void => {
    setTab('video')
    const video = videoRef.current
    if (!video) return
    video.currentTime = seconds
    video.play().catch(() => undefined) // e.g. not loaded yet; the position is still set
  }, [])
  const canPlay = rec !== null && rec.has_video && rec.status !== 'importing'

  const back = (): void => {
    if (!dirty || confirm('Discard the unsaved changes to this report?')) onBack()
  }

  useEffect(() => {
    // Follow the recording while it is processing; load each result once it exists.
    let timer: ReturnType<typeof setTimeout>
    let stopped = false
    let haveTranscript = false
    const tick = async (): Promise<void> => {
      try {
        const r = await getRecording(id)
        if (stopped) return
        setRec(r)
        if (
          !haveTranscript &&
          !['importing', 'imported', 'extracting', 'transcribing'].includes(r.status)
        ) {
          const t = await getTranscript(id).catch(() => null) // 404 until transcribed
          if (stopped) return
          if (t) {
            haveTranscript = true
            setTranscript(t)
          }
        }
        if (r.status === 'ready') {
          const rep = await getReport(id)
          if (!stopped) setReport(rep)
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

  const activeTab: Tab = tab ?? (report || !transcript ? 'report' : 'transcript')

  return (
    <section>
      <div className="toolbar">
        <button className="btn" onClick={back}>
          ← Recordings
        </button>
        <h2 className="toolbar__title">{rec?.original_name ?? 'Recording'}</h2>
        {rec && <span className="muted">{formatDuration(rec.duration_s)}</span>}
      </div>

      {error && <div className="alert alert--error">{error}</div>}

      <div className="tabs" role="tablist">
        {(['report', 'transcript', 'video'] as const).map((t) => (
          <button
            key={t}
            role="tab"
            aria-selected={activeTab === t}
            className={`tab${activeTab === t ? ' tab--active' : ''}`}
            onClick={() => showTab(t)}
          >
            {TAB_LABEL[t]}
          </button>
        ))}
      </div>

      {/* All stay mounted so switching tabs keeps unsaved edits and the playback position. */}
      <div hidden={activeTab !== 'report'}>
        {report && info ? (
          <ReportEditor
            rec={rec!}
            report={report}
            info={info}
            onDirtyChange={setDirty}
            onSeek={canPlay ? seek : null}
          />
        ) : (
          rec && <StatusPanel rec={rec} what="report" />
        )}
      </div>
      <div hidden={activeTab !== 'transcript'}>
        {transcript ? (
          <TranscriptView transcript={transcript} onSeek={canPlay ? seek : null} />
        ) : (
          rec && <StatusPanel rec={rec} what="transcript" />
        )}
      </div>
      <div hidden={activeTab !== 'video'}>
        {rec && info && rec.has_video ? (
          <VideoPanel
            ref={videoRef}
            rec={rec}
            info={info}
            highlights={report?.video_highlights ?? []}
            onSeek={seek}
          />
        ) : (
          rec && <p className="muted">This recording has no video track.</p>
        )}
      </div>
    </section>
  )
}

function StatusPanel({ rec, what }: { rec: Recording; what: string }): React.JSX.Element {
  return (
    <div className="panel">
      <p className="muted">The {what} is not available yet.</p>
      <span className={`badge badge--${rec.status}`}>{STATUS_LABEL[rec.status]}</span>
      {ACTIVE.includes(rec.status) && (
        <progress className="progress" value={rec.progress} max={1} />
      )}
      {rec.error && <div className="error-text">{rec.error}</div>}
      {rec.status === 'failed' && <p className="muted">Go back to the list and click Retry.</p>}
    </div>
  )
}
