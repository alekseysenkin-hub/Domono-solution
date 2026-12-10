import { forwardRef, useState } from 'react'
import { errorMessage, mediaUrl, type BackendInfo } from '../api'
import type { Recording, VideoHighlight } from '../types'

interface Props {
  rec: Recording
  info: BackendInfo
  highlights: VideoHighlight[]
  onSeek: (seconds: number) => void
}

/** The imported video with a strip of the report's highlights; clicking one seeks to it. */
const VideoPanel = forwardRef<HTMLVideoElement, Props>(function VideoPanel(
  { rec, info, highlights, onSeek },
  ref
) {
  const [failed, setFailed] = useState(false)
  const [openError, setOpenError] = useState<string | null>(null)

  if (rec.status === 'importing') {
    return <p className="muted">The video can be played once it is imported.</p>
  }

  const openExternal = (): void => {
    setOpenError(null)
    window.api.openVideoExternally(rec.id).catch((e) => setOpenError(errorMessage(e)))
  }

  return (
    <div className="video">
      {failed ? (
        <div className="alert alert--warn">
          This video&apos;s format can&apos;t be played inside the app.{' '}
          <button className="btn btn--link" onClick={openExternal}>
            Open in the default video player
          </button>
          {openError && <div className="error-text">{openError}</div>}
        </div>
      ) : (
        <video
          ref={ref}
          className="video__player"
          controls
          preload="metadata"
          src={mediaUrl(info, `/recordings/${rec.id}/video`)}
          onError={() => setFailed(true)}
        />
      )}

      {highlights.length > 0 && (
        <>
          <h3>Key video highlights</h3>
          <ol className="highlight-strip">
            {highlights.map((h) => (
              <li key={h.frame}>
                <button
                  className="highlight-card"
                  title={h.description}
                  onClick={() => onSeek(h.time_s)}
                  disabled={failed}
                >
                  <img src={mediaUrl(info, `/recordings/${rec.id}/frames/${h.frame}`)} alt="" />
                  <span className="highlight-card__time">{h.time}</span>
                  <span className="highlight-card__text">{h.description}</span>
                </button>
              </li>
            ))}
          </ol>
        </>
      )}
    </div>
  )
})

export default VideoPanel
