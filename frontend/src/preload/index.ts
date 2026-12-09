import { contextBridge, ipcRenderer } from 'electron'

const api = {
  getBackend: (): Promise<{ url: string; token: string }> => ipcRenderer.invoke('backend:info')
}

export type Api = typeof api

contextBridge.exposeInMainWorld('api', api)
