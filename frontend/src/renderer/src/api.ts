import type {
  BackendSettings,
  Recording,
  Report,
  ReportEdit,
  Transcript,
  UserSettings
} from './types'

export interface BackendInfo {
  url: string
  token: string
}

let backend: Promise<BackendInfo> | null = null

export function backendInfo(): Promise<BackendInfo> {
  backend ??= window.api.getBackend()
  return backend
}

/**
 * URL for <video>/<img>, which can't send the auth header: the backend accepts the token as a
 * query parameter on its media routes only.
 */
export function mediaUrl(info: BackendInfo, path: string): string {
  return `${info.url}${path}?token=${encodeURIComponent(info.token)}`
}

/** A failed backend request: the HTTP status and the parsed `detail` of the error body. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly detail: unknown
  ) {
    super(message)
  }
}

/** Fetch a backend path with the session auth token. Throws ApiError with the backend's detail. */
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const { url, token } = await backendInfo()
  const res = await fetch(`${url}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', 'X-Auth-Token': token, ...init.headers }
  })
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`
    let detail: unknown = undefined
    try {
      detail = (await res.json()).detail
      // FastAPI validation errors (422) are a list of {loc, msg}; structured errors carry a message.
      if (Array.isArray(detail))
        message = detail.map((d: { msg: string }) => d.msg.replace(/^Value error, /, '')).join('; ')
      else if (typeof detail === 'string') message = detail
      else if (detail && typeof (detail as { message?: unknown }).message === 'string')
        message = (detail as { message: string }).message
    } catch {
      // non-JSON error body
    }
    throw new ApiError(message, res.status, detail)
  }
  return (res.status === 204 ? undefined : await res.json()) as T
}

export const listRecordings = (): Promise<Recording[]> => apiFetch('/recordings')

/**
 * Import a video. A file that was imported before is refused with DuplicateImport unless
 * allowDuplicate is set.
 */
export async function importRecording(path: string, allowDuplicate = false): Promise<Recording> {
  try {
    return await apiFetch('/recordings', {
      method: 'POST',
      body: JSON.stringify({ path, allow_duplicate: allowDuplicate })
    })
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) {
      throw new DuplicateImport(path, (e.detail as { existing: Recording }).existing)
    }
    throw e
  }
}

/** The file being imported is already in the app as `existing` (same content). */
export class DuplicateImport extends Error {
  constructor(
    readonly path: string,
    readonly existing: Recording
  ) {
    super(`Already imported as ${existing.original_name}`)
  }
}

export const deleteRecording = (id: string): Promise<void> =>
  apiFetch(`/recordings/${id}`, { method: 'DELETE' })

export const getRecording = (id: string): Promise<Recording> => apiFetch(`/recordings/${id}`)

export const processRecording = (id: string): Promise<Recording> =>
  apiFetch(`/recordings/${id}/process`, { method: 'POST' })

export const getTranscript = (id: string): Promise<Transcript> =>
  apiFetch(`/recordings/${id}/transcript`)

export const getReport = (id: string): Promise<Report> => apiFetch(`/recordings/${id}/report`)

export const saveReport = (id: string, edit: ReportEdit): Promise<Report> =>
  apiFetch(`/recordings/${id}/report`, { method: 'PUT', body: JSON.stringify(edit) })

export const getSettings = (): Promise<BackendSettings> => apiFetch('/settings')

export const saveSettings = (settings: UserSettings): Promise<BackendSettings> =>
  apiFetch('/settings', { method: 'PUT', body: JSON.stringify(settings) })

/** Message of an error from fetch or IPC, without Electron's "Error invoking remote method" prefix. */
export function errorMessage(e: unknown): string {
  return String((e as Error)?.message ?? e).replace(
    /^Error invoking remote method '[^']+': (Error: )?/,
    ''
  )
}
