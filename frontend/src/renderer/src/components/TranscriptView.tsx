import { formatDuration } from '../format'
import type { Transcript } from '../types'

export default function TranscriptView({
  transcript
}: {
  transcript: Transcript
}): React.JSX.Element {
  return (
    <>
      {transcript.provider === 'fake' && (
        <div className="alert alert--warn">
          Demo transcript: no speech recognition was run. Set an OpenAI API key and import the
          recording again to get the real transcript.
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
  )
}
