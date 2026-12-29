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
          Demo transcript: no speech recognition was run. Set an API key and import the recording
          again to get the real transcript.
        </div>
      )}
      {transcript.approximate_times ? (
        <p className="muted hint">
          The transcription model returns no timestamps, so{' '}
          {transcript.aligner ? 'some times' : 'times'} are estimates (within about 30 seconds).
          {transcript.aligner
            ? ' The others were found in the audio on this computer.'
            : ' Turn on timestamp alignment in Settings for exact times.'}
        </p>
      ) : (
        transcript.aligner && (
          <p className="muted hint">
            Times were found in the audio on this computer (the transcription model returns text
            only).
          </p>
        )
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
