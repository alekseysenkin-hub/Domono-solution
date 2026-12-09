export type Status =
  'importing' | 'imported' | 'extracting' | 'transcribing' | 'transcribed' | 'failed'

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

/** A job is running. Keep in sync with ACTIVE_STATUSES in backend/app/storage.py. */
export const ACTIVE: Status[] = ['importing', 'extracting', 'transcribing']

export const STATUS_LABEL: Record<Status, string> = {
  importing: 'Importing',
  imported: 'Imported',
  extracting: 'Extracting audio',
  transcribing: 'Transcribing',
  transcribed: 'Transcribed',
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

export interface BackendSettings {
  provider: string
  has_api_key: boolean
}
