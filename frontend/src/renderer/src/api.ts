let backend: Promise<{ url: string; token: string }> | null = null

/** Fetch a backend path with the session auth token. */
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  backend ??= window.api.getBackend()
  const { url, token } = await backend
  const res = await fetch(`${url}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', 'X-Auth-Token': token, ...init.headers }
  })
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`)
  return (await res.json()) as T
}
