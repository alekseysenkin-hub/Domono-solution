export type Status = 'importing' | 'imported' | 'failed'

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

export const ACTIVE: Status[] = ['importing']
