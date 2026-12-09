import { existsSync, readFileSync, rmSync, writeFileSync } from 'fs'
import { join } from 'path'
import { app, safeStorage } from 'electron'
import type { BackendInfo } from './backend'

/** OpenAI key status as shown to the renderer. The key itself never leaves the main process. */
export interface ApiKeyStatus {
  hasKey: boolean
  hint: string | null // last 4 characters, for "sk-…abcd"
  canEncrypt: boolean
}

const keyFile = (): string => join(app.getPath('userData'), 'openai-key.bin')

function load(): string | null {
  if (!existsSync(keyFile())) return null
  try {
    return safeStorage.decryptString(readFileSync(keyFile()))
  } catch {
    return null // encrypted by another Windows user or machine
  }
}

export function apiKeyStatus(): ApiKeyStatus {
  const key = load()
  return {
    hasKey: key !== null,
    hint: key ? key.slice(-4) : null,
    canEncrypt: safeStorage.isEncryptionAvailable()
  }
}

/** Send the stored key to the backend, which keeps it in memory only. */
export async function pushApiKey(backend: BackendInfo, key = load()): Promise<void> {
  const res = await fetch(`${backend.url}/settings/api-key`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json', 'X-Auth-Token': backend.token },
    body: JSON.stringify({ api_key: key })
  })
  if (!res.ok) throw new Error(`Backend rejected the API key update (${res.status})`)
}

/** Save (encrypted with DPAPI on Windows) or remove the key, then update the backend. */
export async function setApiKey(backend: BackendInfo, key: string | null): Promise<ApiKeyStatus> {
  const trimmed = key?.trim() || null
  if (trimmed) {
    if (!safeStorage.isEncryptionAvailable()) {
      throw new Error('Secure storage is not available on this system, so the key cannot be saved.')
    }
    writeFileSync(keyFile(), safeStorage.encryptString(trimmed), { mode: 0o600 })
  } else {
    rmSync(keyFile(), { force: true })
  }
  await pushApiKey(backend, trimmed)
  return apiKeyStatus()
}
