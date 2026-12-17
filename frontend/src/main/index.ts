import { app, BrowserWindow, dialog, ipcMain, shell } from 'electron'
import { join } from 'path'
import { electronApp, optimizer, is } from '@electron-toolkit/utils'
import icon from '../../resources/icon.png?asset'
import logo from '../../resources/logo.png?asset'
import { startBackend, stopBackend, type BackendInfo } from './backend'
import { apiKeyStatus, isProvider, pushApiKeys, setApiKey } from './apiKey'
import { openRouterKeyUsage } from './openrouterUsage'
import { exportPdf, openLastExport, type PdfRequest } from './pdf'

let backend: BackendInfo | null = null

const VIDEO_EXTENSIONS = ['mp4', 'mov', 'avi', 'mkv', 'ts', 'm4v', 'wmv', '3gp']

function createWindow(): void {
  const mainWindow = new BrowserWindow({
    width: 1200,
    height: 800,
    show: false,
    autoHideMenuBar: true,
    title: 'DOMONO Incident Reports',
    ...(process.platform === 'linux' ? { icon } : {}),
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false
    }
  })

  mainWindow.on('ready-to-show', () => mainWindow.show())

  // A file dropped outside the drop zone would otherwise navigate the window to it.
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (url !== mainWindow.webContents.getURL()) event.preventDefault()
  })

  mainWindow.webContents.setWindowOpenHandler((details) => {
    if (details.url.startsWith('https://')) shell.openExternal(details.url)
    return { action: 'deny' }
  })

  if (is.dev && process.env['ELECTRON_RENDERER_URL']) {
    mainWindow.loadURL(process.env['ELECTRON_RENDERER_URL'])
  } else {
    mainWindow.loadFile(join(__dirname, '../renderer/index.html'))
  }
}

app.whenReady().then(async () => {
  electronApp.setAppUserModelId('com.domono.incidentreports')

  app.on('browser-window-created', (_, window) => optimizer.watchWindowShortcuts(window))

  try {
    backend = await startBackend()
    await pushApiKeys(backend)
  } catch (err) {
    dialog.showErrorBox('Backend failed to start', String(err))
    app.quit()
    return
  }

  ipcMain.handle('backend:info', () => backend)
  ipcMain.handle('apiKey:status', () => apiKeyStatus())
  ipcMain.handle('openrouter:keyUsage', () => openRouterKeyUsage())
  ipcMain.handle('apiKey:set', (_e, provider: unknown, key: unknown) => {
    if (!isProvider(provider)) throw new Error('Unknown AI provider')
    return setApiKey(backend!, provider, typeof key === 'string' ? key : null)
  })

  ipcMain.handle('pdf:export', (event, req: PdfRequest) =>
    exportPdf(BrowserWindow.fromWebContents(event.sender), req, backend!, logo)
  )
  ipcMain.handle('video:openExternal', async (_e, id: unknown) => {
    // The backend resolves the path, so the renderer can only open imported videos.
    if (typeof id !== 'string' || !/^[0-9a-f]{12}$/.test(id)) throw new Error('Bad recording id')
    const res = await fetch(`${backend!.url}/recordings/${id}/video-file`, {
      headers: { 'X-Auth-Token': backend!.token }
    })
    if (!res.ok) throw new Error(`The video is not available (${res.status})`)
    const { path } = (await res.json()) as { path: string }
    const err = await shell.openPath(path)
    if (err) throw new Error(err)
  })
  ipcMain.handle('pdf:openLast', () => openLastExport())

  ipcMain.handle('dialog:openVideos', async (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    const opts: Electron.OpenDialogOptions = {
      title: 'Import recordings',
      properties: ['openFile', 'multiSelections'],
      filters: [
        { name: 'Video recordings', extensions: VIDEO_EXTENSIONS },
        { name: 'All files', extensions: ['*'] }
      ]
    }
    const result = win ? await dialog.showOpenDialog(win, opts) : await dialog.showOpenDialog(opts)
    return result.canceled ? [] : result.filePaths
  })

  createWindow()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
  })
})

app.on('before-quit', stopBackend)

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})
