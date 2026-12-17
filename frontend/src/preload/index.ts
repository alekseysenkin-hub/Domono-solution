import { contextBridge, ipcRenderer, webUtils } from 'electron'
import type { ApiKeyStatus, Provider } from '../main/apiKey'
import type { OpenRouterKeyUsage } from '../main/openrouterUsage'
import type { PdfRequest } from '../main/pdf'

const api = {
  getBackend: (): Promise<{ url: string; token: string }> => ipcRenderer.invoke('backend:info'),
  openVideos: (): Promise<string[]> => ipcRenderer.invoke('dialog:openVideos'),
  /** Absolute path of a drag-and-dropped File (File.path no longer exists in Electron 32+). */
  pathForFile: (file: File): string => webUtils.getPathForFile(file),
  apiKeyStatus: (): Promise<ApiKeyStatus> => ipcRenderer.invoke('apiKey:status'),
  /** Store a provider's API key encrypted (null removes it). It cannot be read back. */
  setApiKey: (provider: Provider, key: string | null): Promise<ApiKeyStatus> =>
    ipcRenderer.invoke('apiKey:set', provider, key),
  /** Spending of the stored OpenRouter key (GET /api/v1/key, called by the main process). */
  openRouterKeyUsage: (): Promise<OpenRouterKeyUsage> => ipcRenderer.invoke('openrouter:keyUsage'),
  /** Shows a save dialog and writes the PDF. Resolves to the saved path, or null if cancelled. */
  exportPdf: (req: PdfRequest): Promise<string | null> => ipcRenderer.invoke('pdf:export', req),
  openLastExport: (): Promise<void> => ipcRenderer.invoke('pdf:openLast'),
  /** Fallback for formats the built-in player can't decode: the OS default player. */
  openVideoExternally: (id: string): Promise<void> => ipcRenderer.invoke('video:openExternal', id)
}

export type Api = typeof api

contextBridge.exposeInMainWorld('api', api)
