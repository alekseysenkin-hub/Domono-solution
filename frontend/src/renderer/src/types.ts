export type Status =
  | 'importing'
  | 'imported'
  | 'extracting'
  | 'transcribing'
  | 'transcribed'
  | 'generating'
  | 'ready'
  | 'failed'

export interface Recording {
  id: string
  original_name: string
  source_path: string
  video_file: string
  size_bytes: number
  duration_s: number
  imported_at: string
  status: Status
  progress: number
  error: string | null
}

/** A job is running (all but the final statuses). Keep in sync with ACTIVE_STATUSES in backend/app/storage.py. */
export const ACTIVE: Status[] = [
  'importing',
  'imported',
  'extracting',
  'transcribing',
  'transcribed',
  'generating'
]

/** A transcript has been saved, so the recording can be opened. */
export const HAS_TRANSCRIPT: Status[] = ['transcribed', 'generating', 'ready']

export const STATUS_LABEL: Record<Status, string> = {
  importing: 'Importing',
  imported: 'Imported',
  extracting: 'Extracting audio',
  transcribing: 'Transcribing',
  transcribed: 'Transcribed',
  generating: 'Generating report',
  ready: 'Ready',
  failed: 'Failed'
}

export interface Segment {
  start: number
  end: number
  text: string
}

export interface Transcript {
  language: string
  duration_s: number
  provider: string
  created_at: string
  segments: Segment[]
}

export interface KeyEvent {
  time: string // H:MM:SS
  description: string
}

export interface Participant {
  name_or_role: string
  description: string
}

export interface Report {
  incident_summary: string
  key_events: KeyEvent[]
  participants: Participant[]
  transcript_text: string
  generated_by: string
  created_at: string
  updated_at: string | null
}

/** The editable part of a report. */
export type ReportEdit = Pick<
  Report,
  'incident_summary' | 'key_events' | 'participants' | 'transcript_text'
>

/** Same rule as the backend (H:MM:SS or M:SS). */
export const TIME_RE = /^(\d+:)?[0-5]?\d:[0-5]\d$/

export function timeToSeconds(time: string): number {
  return time
    .trim()
    .split(':')
    .reduce((acc, part) => acc * 60 + Number(part), 0)
}

export interface BackendSettings {
  provider: string
  has_api_key: boolean
}
