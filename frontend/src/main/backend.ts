import { spawn, type ChildProcess } from 'child_process'
import { randomBytes } from 'crypto'
import { createServer } from 'net'
import { join } from 'path'
import { app } from 'electron'

export interface BackendInfo {
  url: string
  token: string
}

let child: ChildProcess | null = null

function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const srv = createServer()
    srv.once('error', reject)
    srv.listen(0, '127.0.0.1', () => {
      const addr = srv.address()
      const port = typeof addr === 'object' && addr ? addr.port : 0
      srv.close(() => resolve(port))
    })
  })
}

/** Python interpreter and working directory: repo venv in dev, embedded Python when packaged. */
function pythonCommand(): { python: string; cwd: string } {
  const win = process.platform === 'win32'
  if (app.isPackaged) {
    return {
      python: join(process.resourcesPath, 'python', win ? 'python.exe' : 'bin/python3'),
      cwd: join(process.resourcesPath, 'backend')
    }
  }
  const backendDir = join(app.getAppPath(), '..', 'backend')
  return {
    python: join(backendDir, '.venv', win ? 'Scripts/python.exe' : 'bin/python'),
    cwd: backendDir
  }
}

async function waitForHealth(url: string, timeoutMs: number): Promise<void> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (child?.exitCode !== null) throw new Error(`Backend exited with code ${child?.exitCode}`)
    try {
      const r = await fetch(`${url}/health`)
      if (r.ok) return
    } catch {
      // not listening yet
    }
    await new Promise((r) => setTimeout(r, 250))
  }
  throw new Error('Backend did not become healthy in time')
}

export async function startBackend(): Promise<BackendInfo> {
  const port = await freePort()
  const token = randomBytes(24).toString('hex')
  const { python, cwd } = pythonCommand()

  child = spawn(python, ['-m', 'app.main', '--port', String(port), '--watch-parent'], {
    cwd,
    env: {
      ...process.env,
      DOMONO_AUTH_TOKEN: token,
      PYTHONUNBUFFERED: '1',
      // Packaged builds ship ffmpeg.exe/ffprobe.exe; in dev the backend uses PATH.
      ...(app.isPackaged
        ? {
            DOMONO_FFMPEG_DIR: join(process.resourcesPath, 'ffmpeg'),
            DOMONO_ALIGN_MODEL_DIR: join(process.resourcesPath, 'models')
          }
        : {})
    },
    windowsHide: true,
    // stdin stays open as a lifeline: the backend exits when it closes.
    stdio: ['pipe', 'pipe', 'pipe']
  })
  child.stdout?.on('data', (d) => process.stdout.write(`[backend] ${d}`))
  child.stderr?.on('data', (d) => process.stderr.write(`[backend] ${d}`))

  const url = `http://127.0.0.1:${port}`
  await waitForHealth(url, 30_000)
  return { url, token }
}

export function stopBackend(): void {
  if (child && child.exitCode === null) child.kill()
  child = null
}
