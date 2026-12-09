import type { BackendSettings, Recording, Report, Transcript } from './types'

let backend: Promise<{ url: string; token: string }> | null = null

/** Fetch a backend path with the session auth token. Throws with the backend's error detail. */
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  backend ??= window.api.getBackend()
  const { url, token } = await backend
  const res = await fetch(`${url}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', 'X-Auth-Token': token, ...init.headers }
  })
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      detail = (await res.json()).detail ?? detail
    } catch {
      // non-JSON error body
    }
    throw new Error(detail)
  }
  return (res.status === 204 ? undefined : await res.json()) as T
}

export const listRecordings = (): Promise<Recording[]> => apiFetch('/recordings')

export const importRecording = (path: string): Promise<Recording> =>
  apiFetch('/recordings', { method: 'POST', body: JSON.stringify({ path }) })

export const deleteRecording = (id: string): Promise<void> =>
  apiFetch(`/recordings/${id}`, { method: 'DELETE' })

export const getRecording = (id: string): Promise<Recording> => apiFetch(`/recordings/${id}`)

export const processRecording = (id: string): Promise<Recording> =>
  apiFetch(`/recordings/${id}/process`, { method: 'POST' })

export const getTranscript = (id: string): Promise<Transcript> =>
  apiFetch(`/recordings/${id}/transcript`)

export const getReport = (id: string): Promise<Report> => apiFetch(`/recordings/${id}/report`)

export const getSettings = (): Promise<BackendSettings> => apiFetch('/settings')
