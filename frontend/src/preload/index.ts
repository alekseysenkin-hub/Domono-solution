import { contextBridge, ipcRenderer, webUtils } from 'electron'

const api = {
  getBackend: (): Promise<{ url: string; token: string }> => ipcRenderer.invoke('backend:info'),
  openVideos: (): Promise<string[]> => ipcRenderer.invoke('dialog:openVideos'),
  /** Absolute path of a drag-and-dropped File (File.path no longer exists in Electron 32+). */
  pathForFile: (file: File): string => webUtils.getPathForFile(file)
}

export type Api = typeof api

contextBridge.exposeInMainWorld('api', api)
