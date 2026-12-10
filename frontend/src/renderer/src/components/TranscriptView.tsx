import { formatDuration } from '../format'
import type { Transcript } from '../types'

export default function TranscriptView({
  transcript,
  onSeek
}: {
  transcript: Transcript
  onSeek: ((seconds: number) => void) | null
}): React.JSX.Element {
  return (
    <>
      {transcript.provider === 'fake' && (
        <div className="alert alert--warn">
          Demo transcript: no speech recognition was run. Set an OpenAI API key and import the
          recording again to get the real transcript.
        </div>
      )}
      {transcript.approximate_times && (
        <p className="muted hint">
          The transcription model returns no timestamps, so times are approximate (each line starts
          within about 30 seconds of its time).
        </p>
      )}
      {transcript.segments.length === 0 ? (
        <p className="muted">
          {transcript.provider === 'none'
            ? 'This recording has no audio track.'
            : 'No speech was detected in this recording.'}
        </p>
      ) : (
        <ol className="transcript">
          {transcript.segments.map((s, i) => (
            <li key={i} className="transcript__row">
              {onSeek ? (
                <button
                  className="transcript__time time-link"
                  title="Play the video from here"
                  onClick={() => onSeek(s.start)}
                >
                  {formatDuration(s.start)}
                </button>
              ) : (
                <span className="transcript__time">{formatDuration(s.start)}</span>
              )}
              <span>
                {s.speaker && <strong className="transcript__speaker">{s.speaker}: </strong>}
                {s.text}
              </span>
            </li>
          ))}
        </ol>
      )}
    </>
  )
}
