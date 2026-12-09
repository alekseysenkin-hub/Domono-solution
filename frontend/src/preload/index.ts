import { contextBridge, ipcRenderer, webUtils } from 'electron'
import type { ApiKeyStatus } from '../main/apiKey'

const api = {
  getBackend: (): Promise<{ url: string; token: string }> => ipcRenderer.invoke('backend:info'),
  openVideos: (): Promise<string[]> => ipcRenderer.invoke('dialog:openVideos'),
  /** Absolute path of a drag-and-dropped File (File.path no longer exists in Electron 32+). */
  pathForFile: (file: File): string => webUtils.getPathForFile(file),
  apiKeyStatus: (): Promise<ApiKeyStatus> => ipcRenderer.invoke('apiKey:status'),
  /** Store the OpenAI key encrypted (null removes it). It cannot be read back. */
  setApiKey: (key: string | null): Promise<ApiKeyStatus> => ipcRenderer.invoke('apiKey:set', key)
}

export type Api = typeof api

contextBridge.exposeInMainWorld('api', api)
