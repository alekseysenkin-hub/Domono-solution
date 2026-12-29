export type Status =
  | 'importing'
  | 'imported'
  | 'extracting'
  | 'transcribing'
  | 'transcribed'
  | 'analyzing'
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
  has_audio: boolean
  has_video: boolean
  imported_at: string
  status: Status
  progress: number
  error: string | null
  fingerprint?: string | null
}

/** A job is running (all but the final statuses). Keep in sync with ACTIVE_STATUSES in backend/app/storage.py. */
export const ACTIVE: Status[] = [
  'importing',
  'imported',
  'extracting',
  'transcribing',
  'transcribed',
  'analyzing',
  'generating'
]

/** A transcript has been saved, so the recording can be opened. */
export const HAS_TRANSCRIPT: Status[] = ['transcribed', 'analyzing', 'generating', 'ready']

export const STATUS_LABEL: Record<Status, string> = {
  importing: 'Importing',
  imported: 'Imported',
  extracting: 'Extracting audio',
  transcribing: 'Transcribing',
  transcribed: 'Transcribed',
  analyzing: 'Analyzing video',
  generating: 'Generating report',
  ready: 'Ready',
  failed: 'Failed'
}

export interface Segment {
  start: number
  end: number
  text: string
  speaker?: string | null
}

export interface Transcript {
  language: string
  duration_s: number
  provider: string
  created_at: string
  segments: Segment[]
  /** Text-only STT model without alignment: times are estimated within each piece of audio. */
  approximate_times?: boolean
  /** Text-only STT model: the local aligner that timed each sentence (e.g. WhisperX). */
  aligner?: string | null
}

export interface KeyEvent {
  time: string // H:MM:SS
  description: string
}

export interface Participant {
  name_or_role: string
  description: string
}

export interface VideoHighlight {
  time: string // H:MM:SS
  time_s: number
  description: string
  frame: string // file name, served by /recordings/{id}/frames/{frame}
}

export interface HighlightEdit {
  frame: string
  description: string
}

export interface Report {
  incident_summary: string
  key_events: KeyEvent[]
  participants: Participant[]
  video_highlights: VideoHighlight[]
  transcript_text: string
  generated_by: string
  created_at: string
  updated_at: string | null
}

/** The editable part of a report. Highlights can only be removed or re-described. */
export type ReportEdit = Pick<
  Report,
  'incident_summary' | 'key_events' | 'participants' | 'transcript_text'
> & { video_highlights: HighlightEdit[] }

/** Same rule as the backend (H:MM:SS or M:SS). */
export const TIME_RE = /^(\d+:)?[0-5]?\d:[0-5]\d$/

export function timeToSeconds(time: string): number {
  return time
    .trim()
    .split(':')
    .reduce((acc, part) => acc * 60 + Number(part), 0)
}

export interface ModelOption {
  id: string
  label: string
  note: string
}

/** Cloud AI services. OpenRouter serves the same OpenAI models (as "openai/<id>"). */
export type CloudProvider = 'openai' | 'openrouter'

export const PROVIDER_LABEL: Record<CloudProvider, string> = {
  openai: 'OpenAI',
  openrouter: 'OpenRouter'
}

/** Chosen in Settings and saved by the backend (settings.json). */
export interface UserSettings {
  cloud_provider: CloudProvider
  transcription_model: string
  report_model: string
  video_model: string
  video_analysis_enabled: boolean
  alignment_enabled: boolean
}

export interface BackendSettings extends UserSettings {
  provider: CloudProvider | 'fake' // in use; 'fake' only with DOMONO_AI_PROVIDER=fake
  has_api_key: boolean // for cloud_provider
  models: { transcription: ModelOption[]; report: ModelOption[]; video: ModelOption[] }
}
