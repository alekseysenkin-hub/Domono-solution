# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Source of truth

Scope comes from the Statement of Work in `Copy of (no-finance, draft 17.11) Exhibit_SOW_Fix Price _US_Domono.docx.txt`. Read it before making scope or architecture decisions. The implementation plan, with its milestones, is in `/home/user/.claude/plans/create-a-plan-for-woolly-scott.md`.

## Commands

Backend (`backend/`, Python 3.12, managed with uv):
- `uv sync` installs dependencies into `backend/.venv`. The Electron dev build runs that venv's Python.
- `uv run pytest`: tests marked `live` (real OpenAI calls) are skipped by default; run them with `uv run pytest -m live`. Warnings are errors (`filterwarnings`), so an unclosed file or a pydantic serializer warning fails the suite.
- `uv run pytest tests/test_health.py::test_health_is_public` runs a single test.
- `uv run ruff check .` lints and `uv run ruff format .` formats.

Frontend (`frontend/`, electron-vite + React + TS):
- `npm install`
- `npm run dev` starts Electron with HMR. It also spawns the backend, so run `uv sync` in `backend/` first.
- `npm run typecheck` and `npm run lint`

## How Electron and the backend connect

- `frontend/src/main/backend.ts` picks a free port and generates a random token. It spawns `python -m app.main --port N --watch-parent`, passing the token in `DOMONO_AUTH_TOKEN`, then polls `/health` until it responds.
- The renderer gets `{url, token}` over IPC (`backend:info`) and sends the token as `X-Auth-Token` on every request (`frontend/src/renderer/src/api.ts`). Every route except `/health` requires it.
- `--watch-parent` makes the backend exit when its stdin pipe from Electron closes. That prevents an orphaned backend if Electron crashes or is killed; don't change the spawn to `stdio: 'ignore'`.
- The renderer is cross-origin to the backend (the Vite dev server, or `file://`, which sends `Origin: null`). CORS in `backend/app/main.py` allows exactly those two origins. The CSP in `frontend/src/renderer/index.html` allows `connect-src http://127.0.0.1:*`.
- The window runs with `sandbox: true` and `contextIsolation: true`, so the preload can use only `contextBridge` and `ipcRenderer`. Dropped files have no `File.path` in Electron 32+, so the renderer gets their paths through `window.api.pathForFile` (`webUtils.getPathForFile`).

## Recording storage and jobs

- Each recording lives in `<data_dir>/recordings/<id>/`, which holds `meta.json` and `video.<ext>`. The data dir is `%APPDATA%\DomonoReports` on Windows and `~/.local/share/DomonoReports` on Linux, so dev runs write there.
- `backend/app/storage.py` `Store` is the only way to read or change recordings. Its in-memory state is authoritative and thread-safe, and `meta.json` is written atomically to mirror it. `update(..., persist=False)` is for high-frequency progress updates.
- `Store.update()` returns `None` once a recording has been deleted. Background jobs must check for this and stop; see `importer._copy_with_progress`.
- On startup, recordings left in an active status (`ACTIVE_STATUSES`) are marked `failed` as "Interrupted". New pipeline statuses must be added to both `ACTIVE_STATUSES` and the frontend's `ACTIVE` list in `types.ts`.
- `POST /recordings {path}` validates the file with ffprobe synchronously (it must be readable and have an audio track), then copies it in a background task. The backend reads the file straight from disk; the video is never uploaded over HTTP.
- Background tasks are started with `api._spawn`, which keeps a reference so the task isn't garbage-collected mid-flight.
- After a successful import, the same task runs `pipeline.Pipeline.run`. It moves the recording through `extracting` → `transcribing` → `transcribed` → `generating` → `ready`, or to `failed`. Every status except `ready` and `failed` means a job is running, so a restart marks it interrupted.
- `POST /recordings/{id}/process` is the UI's Retry button. It is allowed only for `failed` recordings. It resumes from `transcript.json` when one exists, so a failed report step doesn't pay for transcription again. It refuses `ready` recordings, because re-running would overwrite the report and the user's edits.
- `media.extract_audio` takes only the first audio track (`-map 0:a:0 -vn`) as mono 16 kHz 32 kbps MP3. It splits that into `chunk_seconds` parts (10 min each) and uses ffmpeg's segment list for each chunk's start time.
- Chunks are transcribed in parallel. A semaphore shared across the whole app caps concurrent uploads at `transcribe_concurrency`. The pipeline adds each chunk's start time to its segments' timestamps. The result is written to `transcript.json`, and the `audio/` folder is deleted after every run.
- Tests generate their media with ffmpeg `lavfi` sources (`tests/conftest.py`), so ffmpeg and ffprobe must be on PATH. Packaged builds instead find them through `DOMONO_FFMPEG_DIR`.

## What is being built

A **prototype** Windows desktop app for DOMONO's body-worn camera. It turns the audio of camera recordings into structured incident reports that security staff review, edit, finalize and export to PDF. The prototype validates the workflow end to end; it is not a production product.

## Planned architecture (from the SOW)

- **Desktop shell:** Electron wrapping a web frontend.
- **Frontend:** 2 to 3 screens: import recordings, view the transcript, and edit the report and export it to PDF. It talks only to the local backend API.
- **Local backend:** Python FastAPI, running on the user's machine. It handles:
  - recording import and storage
  - Speech-to-Text
  - LLM processing of the transcript and report generation
  - the API the frontend calls
- **AI provider:** OpenAI API is the current target, used for both STT and the LLM. **Transcription and report generation must sit behind internal interfaces**, so that another cloud platform or a locally hosted model can replace them without changes to the rest of the app. Do not let provider SDK calls leak outside those adapters.
- **Storage:** recordings, transcripts and reports are kept in local OS file storage. There is no database or server-side storage.
- **Packaging:** an unsigned Windows 11 x64 installer. Other operating systems are out of scope. The installer is built **on Linux**:
  - electron-builder produces the NSIS installer and uses Wine only for rcedit.
  - The backend is **not** frozen with PyInstaller, which can't cross-compile. It ships with the Windows embeddable Python plus `win_amd64` wheels fetched by `pip download --platform win_amd64`.
  - `ffmpeg.exe` is bundled.
  - When packaged, Electron runs `resources/python/python.exe` with working directory `resources/backend`.

### AI providers (implemented)

- `backend/app/ai/interfaces.py` defines `Transcriber`, `Segment`, `Transcript`, and `AIError`. An `AIError` message is shown to the user as-is.
- `ai/openai_impl.py` is the only module that imports `openai`. It maps SDK exceptions to `AIError`. The SDK itself retries 429s, 5xx responses and connection errors.
- `ai/fake_impl.py` produces placeholder segments with no network access.
- `ai.make_transcriber(settings)` picks the provider. Tests override it through `app.state.pipeline.transcriber_factory`.
- These environment variables are read by `config.Settings`:
  - `DOMONO_AI_PROVIDER`: `openai` (default) or `fake`, for demos with no key.
  - `DOMONO_OPENAI_BASE_URL`: for example a US data-residency endpoint, or a local mock.
  - `DOMONO_TRANSCRIPTION_MODEL`: default `whisper-1`. The model must return segment timestamps through `verbose_json`.
  - Electron passes its own environment through to the backend, so these can be set when running `npm run dev`.
- Report generation lives in `backend/app/report.py`, which is provider-agnostic:
  - The transcript is split into `report_window_seconds` windows (15 min), using each segment's start time. Windows with no speech are dropped.
  - `ReportGenerator.extract` drafts each window in parallel. If there is more than one window, a single `merge` call combines the drafts.
  - `transcript_text` is built locally from the transcript, never by the LLM.
  - An empty transcript skips the LLM entirely.
  - `ReportDraft` (in `interfaces.py`) doubles as the Structured Outputs JSON schema. Every field in it must stay required with no default, as strict mode requires.
  - Prompts are in `ai/prompts.py`, so another chat provider can reuse them.
  - Event times are `H:MM:SS` strings copied from the transcript's `[H:MM:SS]` markers.
- `DOMONO_REPORT_MODEL` sets the report model (default `gpt-5.4-mini`).
- The tests (`tests/conftest.py`) use the `fake` provider. `tests/test_openai_adapter.py` exercises the real SDK path with an `httpx.MockTransport`.
- The OpenAI key is handled in `frontend/src/main/apiKey.ts`:
  - It is encrypted with Electron `safeStorage` and stored at `userData/openai-key.bin`.
  - The main process pushes it to the backend at startup and on every change (`PUT /settings/api-key`). The backend keeps it in memory only.
  - The renderer can set or remove the key, but it can never read it back. It only sees `hasKey` and the last 4 characters.

### Report editing and PDF

- `PUT /recordings/{id}/report` takes a `ReportEdit` (all four sections) and is allowed only when the recording is `ready`.
  - It keeps `generated_by` and `created_at`, and sets `updated_at`.
  - Event times must match `TIME_RE` in `report.py`. The renderer's `types.ts` copies that rule, so keep the two in step.
  - `transcript.json` is never changed by edits. Corrections to the transcript live only in the report's `transcript_text`.
- The PDF is built by the Electron main process (`frontend/src/main/pdf.ts`):
  - The renderer sends the saved report (if the user has unsaved edits, Export saves them first).
  - The main process shows the save dialog, escapes every value into an HTML template, and loads it from a temp file into a hidden window that is sandboxed with JavaScript disabled.
  - It calls `printToPDF` (US Letter, page-number footer), then deletes the temp file.
  - The renderer can open only the most recent export (`pdf:openLast`), never an arbitrary path.
- To drive the dev app in tests, run `npx electron-vite dev --inspect <port> -- --remote-debugging-port=<port>`. The renderer is reachable over CDP, and the main process over the Node inspector (`process.mainModule.require('electron')`, for example to stub `dialog.showSaveDialog`).

### Windows build (`scripts/build-win.sh`)

- Run `scripts/build-win.sh`, or `npm run build:win` from `frontend/`. The installer is written to `frontend/dist/*-setup.exe`. Add `--stage-only` to stop once `build/win/` is staged (the `python/`, `backend/` and `ffmpeg/` folders that electron-builder copies into `resources/`).
- Downloads are cached in `build/cache` and checked against the SHA-256 hashes pinned in the script.
- The NSIS step runs a **32-bit** stub under Wine to generate the uninstaller, so the system Wine needs i386 support: `sudo dpkg --add-architecture i386 && sudo apt update && sudo apt install wine32:i386`. electron-builder's `toolsets.wine: 1.0.1` bundle is broken on Linux, because it ships no Windows DLLs.
- `python312._pth` replaces `sys.path` entirely, and the working directory is **not** included. That's why it lists `..\backend` explicitly.
- Bytecode is precompiled with `unchecked-hash` .pyc files, which Python uses without checking the source. Always re-stage after changing backend code; never patch the `.py` files in `build/win` by hand.
- Backend code must not import packages that only the dev dependencies provide. For example, openai ≥3 uses `httpx2`, not `httpx`. The script checks this with `uv run --isolated --no-dev`.
- Windows refuses to rename or delete an open file. Close a file before calling `replace`, `unlink` or `rmtree` on it (see `importer._copy_with_progress`).
- The build uses its own Wine prefix (`build/wineprefix`), because a `~/.wine` created before wine32 was installed is 64-bit only.
- To test the installer under Wine:
  - Use a throwaway `WINEPREFIX`, because Wine links its Desktop to the real `~/Desktop` and the installer creates a desktop shortcut there.
  - Run `setup.exe /S` for a silent per-user install into `%LOCALAPPDATA%\Programs\domono-incident-reports`.
  - Wine's `powershell.exe` is a stub that returns success for everything, so the installer's "app is running" check aborts with exit 2. Replace the stub in `system32` and `syswow64` with any program that exits non-zero.
  - The installed app starts and launches its backend under Wine, but the Chromium renderer doesn't come up, so test the UI on real Windows.
- To smoke-test the packaged backend under 64-bit Wine, run it from `frontend/dist/win-unpacked/resources/backend` with `sleep 900 | wine ../python/python.exe -m app.main --port N --watch-parent 2>&1 | cat > log`, setting `DOMONO_FFMPEG_DIR` to a `Z:\…\ffmpeg` path.
  - Python under Wine fails with "Invalid handle" if stdout is redirected to a file, so pipe it through `cat` as shown.
  - It also needs a stdin pipe, as Electron provides.

### Workflow the code must support

1. The camera mounts over USB as an ordinary drive.
2. The user imports video by drag-and-drop or through the file picker.
3. The audio track is extracted. **Only the audio is ever sent to the cloud, never the video stream.** Connections must be encrypted.
4. STT produces a transcript.
5. An LLM extracts the report.
6. The transcript and report are saved locally.
7. The user edits and saves the report, then exports it to PDF.

### Report content

The report has four sections:
- a brief description of the incident
- key events with time markers
- participants mentioned in the recording
- the full transcript text

There are no predefined incident types and no customer-specific templates; both are explicitly out of scope.

### Constraints that affect implementation

- Recordings can be **up to 4 hours** long. Anything over 15 minutes may be processed in sequential transcript windows: extract from each window, then merge into one report. Also plan for STT upload size and duration limits (chunk the audio).
- Recordings are English only.
- Target hardware: x86-64, 16 GB RAM, no GPU, an Internet connection.
- The rough target is 10 to 30 minutes to process a 4-hour recording. This is not an acceptance criterion.
- Configure the AI platform so customer content is not used for training and not retained, using US regions where possible.

## Acceptance checks (these define "done")

All checks run on the customer's workstation, using the approved recordings:

1. The installer installs the app and the app launches.
2. A recording imports from a mounted USB drive.
3. A transcript is produced and displayed.
4. A report is produced with the sections listed above.
5. The report can be edited, the edits are saved, and it exports to PDF.
6. The source code is delivered.
