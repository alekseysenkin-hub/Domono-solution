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

// Inline SVG of the app's logo (shield with a camera lens), as in the app header.
const LOGO = `<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
  <path d="M12 2.5 4.5 5.5v6c0 4.7 3.2 8.6 7.5 10 4.3-1.4 7.5-5.3 7.5-10v-6z" fill="none"
    stroke="#fff" stroke-width="1.8" stroke-linejoin="round"/>
  <circle cx="12" cy="11.5" r="3.6" fill="none" stroke="#fff" stroke-width="1.8"/>
  <circle cx="12" cy="11.5" r="1.3" fill="#fff"/></svg>`

const section = (n: number, title: string): string =>
  `<h2><span class="num">${n}</span>${title}</h2>`

export function reportHtml(
  { recording, report }: PdfRequest,
  frames: Map<string, string> = new Map()
): string {
  const events = report.key_events.length
    ? `<table class="grid"><thead><tr><th class="time">Time</th><th>Event</th></tr></thead><tbody>${report.key_events
        .map(
          (e) =>
            `<tr><td class="time"><span class="pill">${esc(e.time)}</span></td><td>${esc(e.description)}</td></tr>`
        )
        .join('')}</tbody></table>`
    : '<p class="muted empty">None recorded.</p>'
  const participants = report.participants.length
    ? `<table class="grid"><thead><tr><th class="who">Name or role</th><th>Description</th></tr></thead><tbody>${report.participants
        .map(
          (p) =>
            `<tr><td class="who">${esc(p.name_or_role)}</td><td>${esc(p.description)}</td></tr>`
        )
        .join('')}</tbody></table>`
    : '<p class="muted empty">None identified.</p>'
  const highlights = report.video_highlights.length
    ? `<div class="highlights">${report.video_highlights
        .map((h) => {
          const src = frames.get(h.frame)
          const img = src
            ? `<img src="${src}" alt="">`
            : '<div class="noimg">Image unavailable</div>'
          return `<figure><div class="frame">${img}<span class="stamp">${esc(h.time)}</span></div><figcaption>${esc(h.description)}</figcaption></figure>`
        })
        .join('')}</div>`
    : '<p class="muted empty">None.</p>'

  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<title>Incident report: ${esc(recording.original_name)}</title>
<style>
  /* Same palette as the app (renderer main.css). */
  :root { --navy-900: #0b1d35; --navy-700: #12305a; --primary: #1f5fbf; --primary-50: #eef4fd;
          --primary-100: #dbe7fa; --border: #dde3eb; --text: #16202e; --muted: #64707f; }
  * { box-sizing: border-box; }
  body { font-family: 'Segoe UI', Arial, sans-serif; font-size: 10.5pt; color: var(--text);
         margin: 0; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  p { margin: 0; line-height: 1.5; white-space: pre-wrap; }
  .muted { color: var(--muted); }

  .masthead { display: flex; align-items: center; justify-content: space-between;
              padding: 12pt 16pt; border-radius: 8pt; color: #fff;
              background: radial-gradient(120% 180% at 100% 0%, rgba(80,150,255,.35), transparent 55%),
                          linear-gradient(100deg, #0b1d35 0%, #12305a 45%, #1f5fbf 100%); }
  .brand { display: flex; align-items: center; gap: 8pt; }
  .mark { display: inline-flex; align-items: center; justify-content: center; width: 26pt;
          height: 26pt; border-radius: 7pt; background: rgba(255,255,255,.14);
          border: 1px solid rgba(255,255,255,.28); }
  .name { font-weight: 700; letter-spacing: .22em; font-size: 12pt; }
  .product { font-weight: 300; font-size: 12pt; color: rgba(255,255,255,.85); padding-left: 8pt;
             border-left: 1px solid rgba(255,255,255,.35); }
  .doctype { font-size: 8pt; letter-spacing: .14em; text-transform: uppercase;
             color: rgba(255,255,255,.8); }

  h1 { font-size: 20pt; font-weight: 650; letter-spacing: -.01em; margin: 16pt 0 10pt; }

  .meta { display: grid; grid-template-columns: repeat(3, 1fr); gap: 1px; margin-bottom: 12pt;
          border: 1px solid var(--border); border-radius: 6pt; overflow: hidden;
          background: var(--border); }
  .meta div { background: #f8fafc; padding: 6pt 9pt; }
  .meta dt { font-size: 7.5pt; letter-spacing: .08em; text-transform: uppercase;
             color: var(--muted); font-weight: 600; }
  .meta dd { margin: 2pt 0 0; font-weight: 600; font-variant-numeric: tabular-nums; }

  .notice { border: 1px solid #f0dca6; border-left: 3pt solid #d99a00; border-radius: 5pt;
            background: #fff7e3; color: #5c4100; padding: 6pt 9pt; font-size: 9pt; line-height: 1.45; }

  h2 { display: flex; align-items: center; gap: 7pt; font-size: 12.5pt; font-weight: 650;
       color: var(--navy-700); margin: 20pt 0 8pt; padding-bottom: 5pt;
       border-bottom: 1.5pt solid var(--primary-100); break-after: avoid; }
  .num { display: inline-flex; align-items: center; justify-content: center; width: 16pt;
         height: 16pt; border-radius: 4pt; font-size: 8.5pt; color: #fff;
         background: linear-gradient(135deg, #1f5fbf, #12305a); }
  .empty { font-style: italic; }

  .grid { width: 100%; border-collapse: separate; border-spacing: 0;
          border: 1px solid var(--border); border-radius: 6pt; overflow: hidden; }
  .grid th, .grid td { padding: 5pt 8pt; text-align: left; vertical-align: top; line-height: 1.4;
                       border-bottom: 1px solid var(--border); }
  .grid tbody tr:last-child td { border-bottom: none; }
  .grid tbody tr:nth-child(even) td { background: #fafbfd; }
  .grid th { background: var(--primary-50); color: var(--navy-700); font-size: 7.5pt;
             font-weight: 600; letter-spacing: .08em; text-transform: uppercase; }
  .grid tr { break-inside: avoid; }
  .time { width: 66pt; white-space: nowrap; }
  .who { width: 150pt; font-weight: 600; }
  .pill { display: inline-block; padding: 0 6pt; border-radius: 99pt; font-size: 9pt;
          font-weight: 600; font-variant-numeric: tabular-nums; color: var(--navy-700);
          background: var(--primary-100); }

  .highlights { display: grid; grid-template-columns: 1fr 1fr; gap: 12pt 14pt; }
  figure { margin: 0; break-inside: avoid; }
  .frame { position: relative; border-radius: 6pt; overflow: hidden; background: #000; }
  .frame img { width: 100%; display: block; }
  .stamp { position: absolute; left: 5pt; bottom: 5pt; padding: 0 6pt; border-radius: 99pt;
           font-size: 8.5pt; font-weight: 600; color: #fff; background: rgba(11,29,53,.82);
           font-variant-numeric: tabular-nums; }
  figcaption { font-size: 9.5pt; line-height: 1.4; margin-top: 4pt; }
  .noimg { padding: 34pt 0; text-align: center; color: #c9d2de; font-size: 9pt; }

  .signoff { margin-top: 24pt; padding: 10pt 14pt 14pt; break-inside: avoid;
             border: 1px solid var(--border); border-top: 3pt solid var(--primary);
             border-radius: 6pt; background: #f8fafc; }
  .signoff h3 { margin: 0 0 4pt; font-size: 8pt; letter-spacing: .1em; text-transform: uppercase;
                color: var(--navy-700); }
  .signoff table { border-collapse: collapse; }
  .signoff td { padding: 14pt 18pt 0 0; color: var(--muted); }
  .line { display: inline-block; width: 170pt; border-bottom: 1px solid #5a6676; }

  .transcript { font-size: 9pt; line-height: 1.45; padding: 8pt 10pt; border-radius: 6pt;
                border: 1px solid var(--border); background: #fafbfd; }
</style></head>
<body>
  <header class="masthead">
    <div class="brand"><span class="mark">${LOGO}</span><span class="name">DOMONO</span>
      <span class="product">Incident Reports</span></div>
    <span class="doctype">Incident report</span>
  </header>

  <h1>Incident Report</h1>
  <dl class="meta">
    <div><dt>Recording</dt><dd>${esc(recording.original_name)}</dd></div>
    <div><dt>Recording length</dt><dd>${fmtDuration(recording.duration_s)}</dd></div>
    <div><dt>Imported</dt><dd>${fmtDate(recording.imported_at)}</dd></div>
    <div><dt>Report drafted</dt><dd>${fmtDate(report.created_at)}</dd></div>
    <div><dt>Last edited</dt><dd>${fmtDate(report.updated_at)}</dd></div>
    <div><dt>Video highlights</dt><dd>${report.video_highlights.length}</dd></div>
  </dl>
  <div class="notice">Drafted with AI assistance from the recording's audio${
    report.video_highlights.length ? ' and video frames' : ''
  }, then reviewed and edited by staff. Verify important details against the original
    recording.</div>

  ${section(1, 'Incident summary')}
  <p>${esc(report.incident_summary)}</p>

  ${section(2, 'Key events')}
  ${events}

  ${section(3, 'Key video highlights')}
  ${highlights}

  ${section(4, 'Participants')}
  ${participants}

  <div class="signoff">
    <h3>Review and sign-off</h3>
    <table>
      <tr><td>Reviewed by: <span class="line"></span></td>
          <td>Date: <span class="line" style="width:100pt"></span></td></tr>
      <tr><td>Signature: <span class="line"></span></td><td></td></tr>
    </table>
  </div>

  ${section(5, 'Transcript')}
  <p class="transcript">${esc(report.transcript_text)}</p>
</body></html>`
}

// The footer is rendered separately by Chromium: inline styles only, colors need print-color-adjust.
const FOOTER = `<div style="width:100%;padding:0 0.6in;font-family:'Segoe UI',Arial,sans-serif;
  -webkit-print-color-adjust:exact"><div style="display:flex;justify-content:space-between;
  padding-top:5px;border-top:1px solid #dbe7fa;font-size:7.5px;color:#64707f">
  <span><b style="color:#12305a;letter-spacing:.18em">DOMONO</b>&nbsp;&nbsp;<span class="title"></span></span>
  <span>Page <b style="color:#12305a"><span class="pageNumber"></span></b> of <span class="totalPages"></span></span></div></div>`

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
