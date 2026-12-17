import { existsSync, readFileSync, rmSync, writeFileSync } from 'fs'
import { join } from 'path'
import { app, safeStorage } from 'electron'
import type { BackendInfo } from './backend'

/** The cloud AI services a key can be stored for (each has its own key). */
export const PROVIDERS = ['openai', 'openrouter'] as const
export type Provider = (typeof PROVIDERS)[number]

export const isProvider = (value: unknown): value is Provider =>
  PROVIDERS.includes(value as Provider)

/** API key status as shown to the renderer. The keys themselves never leave the main process. */
export interface ApiKeyStatus {
  keys: Record<Provider, { hasKey: boolean; hint: string | null }> // hint: last 4 characters
  canEncrypt: boolean
}

// openai-key.bin is the file name from before OpenRouter was added.
const keyFile = (provider: Provider): string => join(app.getPath('userData'), `${provider}-key.bin`)

export function loadApiKey(provider: Provider): string | null {
  if (!existsSync(keyFile(provider))) return null
  try {
    return safeStorage.decryptString(readFileSync(keyFile(provider)))
  } catch {
    return null // encrypted by another Windows user or machine
  }
}

export function apiKeyStatus(): ApiKeyStatus {
  const entry = (provider: Provider): ApiKeyStatus['keys'][Provider] => {
    const key = loadApiKey(provider)
    return { hasKey: key !== null, hint: key ? key.slice(-4) : null }
  }
  return {
    keys: { openai: entry('openai'), openrouter: entry('openrouter') },
    canEncrypt: safeStorage.isEncryptionAvailable()
  }
}

/** Send a stored key to the backend, which keeps it in memory only. */
async function pushApiKey(
  backend: BackendInfo,
  provider: Provider,
  key = loadApiKey(provider)
): Promise<void> {
  const res = await fetch(`${backend.url}/settings/api-key`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json', 'X-Auth-Token': backend.token },
    body: JSON.stringify({ api_key: key, provider })
  })
  if (!res.ok) throw new Error(`Backend rejected the API key update (${res.status})`)
}

/** At startup: every stored key, so switching provider in Settings needs no new key push. */
export async function pushApiKeys(backend: BackendInfo): Promise<void> {
  await Promise.all(PROVIDERS.map((p) => pushApiKey(backend, p)))
}

/** Save (encrypted with DPAPI on Windows) or remove a key, then update the backend. */
export async function setApiKey(
  backend: BackendInfo,
  provider: Provider,
  key: string | null
): Promise<ApiKeyStatus> {
  const trimmed = key?.trim() || null
  if (trimmed) {
    if (!safeStorage.isEncryptionAvailable()) {
      throw new Error('Secure storage is not available on this system, so the key cannot be saved.')
    }
    writeFileSync(keyFile(provider), safeStorage.encryptString(trimmed), { mode: 0o600 })
  } else {
    rmSync(keyFile(provider), { force: true })
  }
  await pushApiKey(backend, provider, trimmed)
  return apiKeyStatus()
}
