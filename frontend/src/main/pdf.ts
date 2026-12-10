import { randomBytes } from 'crypto'
import { rm, writeFile } from 'fs/promises'
import { join, parse } from 'path'
import { app, BrowserWindow, dialog, shell } from 'electron'
import type { BackendInfo } from './backend'

/** What the renderer sends for export: the saved report plus recording details. */
export interface PdfRequest {
  recording: { id: string; original_name: string; duration_s: number; imported_at: string }
  report: {
    incident_summary: string
    key_events: { time: string; description: string }[]
    participants: { name_or_role: string; description: string }[]
    video_highlights: { time: string; description: string; frame: string }[]
    transcript_text: string
    generated_by: string
    created_at: string
    updated_at: string | null
  }
}

let lastExport: string | null = null

const esc = (s: unknown): string =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!
  )

const fmtDate = (iso: string | null): string =>
  iso ? new Date(iso).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' }) : '—'

function fmtDuration(seconds: number): string {
  const s = Math.round(seconds)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return `${h}:${String(m).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}

const FRAME_NAME = /^[\w-]+\.jpg$/

/** Highlight frames as data: URIs; the print window has no network access or scripts. */
async function loadFrames(req: PdfRequest, backend: BackendInfo): Promise<Map<string, string>> {
  const frames = new Map<string, string>()
  if (!/^[0-9a-f]{12}$/.test(req.recording.id)) return frames
  for (const h of req.report.video_highlights) {
    if (!FRAME_NAME.test(h.frame)) continue
    const res = await fetch(`${backend.url}/recordings/${req.recording.id}/frames/${h.frame}`, {
      headers: { 'X-Auth-Token': backend.token }
    })
    if (!res.ok) continue
    const data = Buffer.from(await res.arrayBuffer()).toString('base64')
    frames.set(h.frame, `data:image/jpeg;base64,${data}`)
  }
  return frames
}

export function reportHtml(
  { recording, report }: PdfRequest,
  frames: Map<string, string> = new Map()
): string {
  const events = report.key_events.length
    ? `<table class="grid"><thead><tr><th class="time">Time</th><th>Event</th></tr></thead><tbody>${report.key_events
        .map((e) => `<tr><td class="time">${esc(e.time)}</td><td>${esc(e.description)}</td></tr>`)
        .join('')}</tbody></table>`
    : '<p class="muted">None recorded.</p>'
  const participants = report.participants.length
    ? `<table class="grid"><thead><tr><th class="who">Name or role</th><th>Description</th></tr></thead><tbody>${report.participants
        .map(
          (p) =>
            `<tr><td class="who">${esc(p.name_or_role)}</td><td>${esc(p.description)}</td></tr>`
        )
        .join('')}</tbody></table>`
    : '<p class="muted">None identified.</p>'
  const highlights = report.video_highlights.length
    ? `<div class="highlights">${report.video_highlights
        .map((h) => {
          const src = frames.get(h.frame)
          const img = src
            ? `<img src="${src}" alt="">`
            : '<div class="noimg">Image unavailable</div>'
          return `<figure>${img}<figcaption><b>${esc(h.time)}</b> ${esc(h.description)}</figcaption></figure>`
        })
        .join('')}</div>`
    : '<p class="muted">None.</p>'

  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<title>Incident report: ${esc(recording.original_name)}</title>
<style>
  body { font-family: 'Segoe UI', Arial, sans-serif; font-size: 10.5pt; color: #111; margin: 0; }
  h1 { font-size: 18pt; margin: 0 0 12pt; }
  h2 { font-size: 12.5pt; margin: 18pt 0 6pt; padding-bottom: 3pt; border-bottom: 1px solid #999;
       break-after: avoid; }
  p { margin: 0; line-height: 1.45; white-space: pre-wrap; }
  .meta { border-collapse: collapse; margin-bottom: 10pt; }
  .meta td { padding: 2pt 14pt 2pt 0; vertical-align: top; }
  .meta td:first-child { color: #555; }
  .notice { border: 1px solid #c9a227; background: #fff8e1; padding: 6pt 8pt; font-size: 9.5pt; }
  .grid { width: 100%; border-collapse: collapse; }
  .grid th, .grid td { border: 1px solid #bbb; padding: 4pt 6pt; text-align: left;
                       vertical-align: top; line-height: 1.4; }
  .grid th { background: #f0f0f0; }
  .grid tr { break-inside: avoid; }
  .time { width: 60pt; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .who { width: 150pt; }
  .muted { color: #666; }
  .highlights { display: grid; grid-template-columns: 1fr 1fr; gap: 10pt 14pt; }
  figure { margin: 0; break-inside: avoid; }
  figure img { width: 100%; border: 1px solid #bbb; display: block; }
  figcaption { font-size: 9.5pt; line-height: 1.35; margin-top: 3pt; }
  .noimg { border: 1px dashed #bbb; padding: 30pt 0; text-align: center; color: #666; }
  .transcript { font-size: 9pt; line-height: 1.4; }
  .signoff { margin-top: 28pt; break-inside: avoid; }
  .signoff td { padding: 14pt 18pt 0 0; }
  .line { display: inline-block; width: 170pt; border-bottom: 1px solid #333; }
</style></head>
<body>
  <h1>Incident Report</h1>
  <table class="meta">
    <tr><td>Recording</td><td>${esc(recording.original_name)}</td></tr>
    <tr><td>Recording length</td><td>${fmtDuration(recording.duration_s)}</td></tr>
    <tr><td>Imported</td><td>${fmtDate(recording.imported_at)}</td></tr>
    <tr><td>Report drafted</td><td>${fmtDate(report.created_at)}</td></tr>
    <tr><td>Last edited</td><td>${fmtDate(report.updated_at)}</td></tr>
  </table>
  <div class="notice">Drafted with AI assistance from the recording's audio${
    report.video_highlights.length ? ' and video frames' : ''
  }, then reviewed and edited by staff. Verify important details against the original
    recording.</div>

  <h2>1. Incident summary</h2>
  <p>${esc(report.incident_summary)}</p>

  <h2>2. Key events</h2>
  ${events}

  <h2>3. Key video highlights</h2>
  ${highlights}

  <h2>4. Participants</h2>
  ${participants}

  <table class="signoff">
    <tr><td>Reviewed by: <span class="line"></span></td>
        <td>Date: <span class="line" style="width:100pt"></span></td></tr>
    <tr><td>Signature: <span class="line"></span></td><td></td></tr>
  </table>

  <h2>5. Transcript</h2>
  <p class="transcript">${esc(report.transcript_text)}</p>
</body></html>`
}

const FOOTER = `<div style="font-size:8px;color:#666;width:100%;padding:0 0.6in;display:flex;
  justify-content:space-between;font-family:Arial,sans-serif"><span class="title"></span>
  <span>Page <span class="pageNumber"></span> of <span class="totalPages"></span></span></div>`

async function renderPdf(html: string): Promise<Buffer> {
  const file = join(app.getPath('temp'), `domono-report-${randomBytes(6).toString('hex')}.html`)
  await writeFile(file, html, 'utf-8')
  const win = new BrowserWindow({
    show: false,
    webPreferences: { sandbox: true, contextIsolation: true, javascript: false }
  })
  try {
    await win.loadFile(file)
    return await win.webContents.printToPDF({
      pageSize: 'Letter',
      margins: { top: 0.6, bottom: 0.7, left: 0.6, right: 0.6 },
      printBackground: true,
      displayHeaderFooter: true,
      headerTemplate: '<span></span>',
      footerTemplate: FOOTER
    })
  } finally {
    win.destroy()
    await rm(file, { force: true })
  }
}

/** Ask where to save, then render and write the PDF. Returns the path, or null if cancelled. */
export async function exportPdf(
  parent: BrowserWindow | null,
  req: PdfRequest,
  backend: BackendInfo
): Promise<string | null> {
  const opts: Electron.SaveDialogOptions = {
    title: 'Export report as PDF',
    defaultPath: join(
      app.getPath('documents'),
      `${parse(req.recording.original_name).name} incident report.pdf`
    ),
    filters: [{ name: 'PDF', extensions: ['pdf'] }]
  }
  const { canceled, filePath } = parent
    ? await dialog.showSaveDialog(parent, opts)
    : await dialog.showSaveDialog(opts)
  if (canceled || !filePath) return null
  await writeFile(filePath, await renderPdf(reportHtml(req, await loadFrames(req, backend))))
  lastExport = filePath
  return filePath
}

/** Open the most recent export. Only that path: the renderer cannot open arbitrary files. */
export async function openLastExport(): Promise<void> {
  if (lastExport) {
    const err = await shell.openPath(lastExport)
    if (err) throw new Error(err)
  }
}
