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
- `POST /recordings {path}` validates the file with ffprobe synchronously, then copies it in a background task. The file must be readable and have an audio track; a video with no audio is also accepted when Video analysis is on (`has_audio`/`has_video` in `meta.json`). The backend reads the file straight from disk; the video is never uploaded over HTTP.
- Duplicate imports: `importer.fingerprint` (SHA-256 of the size plus 4 MiB at the start, middle and end; a full hash would mean reading a multi-GB file twice) is stored as `RecordingMeta.fingerprint`. `POST /recordings` answers 409 `{detail: {message, existing}}` when `find_duplicate` matches (a ready match preferred; older recordings without a fingerprint are fingerprinted from their stored copy), unless `allow_duplicate` is set. The renderer turns the 409 into `DuplicateImport` (`api.ts`) and shows Open existing / Import again / Skip. Nothing is reused between recordings; Retry is the only resume path.
- Background tasks are started with `api._spawn`, which keeps a reference so the task isn't garbage-collected mid-flight.
- After a successful import, the same task runs `pipeline.Pipeline.run`. It moves the recording through `extracting` → `transcribing` → `transcribed` → `analyzing` → `generating` → `ready`, or to `failed`. Frame sampling for video analysis starts as a background task at the beginning of the job, in parallel with audio extraction and STT; `analyzing` waits for it and then runs the vision requests. Every status except `ready` and `failed` means a job is running, so a restart marks it interrupted.
- `POST /recordings/{id}/process` is the UI's Retry button. It is allowed only for `failed` recordings. It resumes from `transcript.json` and `video.json` when they exist, so a failed later step doesn't pay for earlier ones again (`Pipeline.first_status`). It refuses `ready` recordings, because re-running would overwrite the report and the user's edits.
- `media.extract_audio` takes only the first audio track (`-map 0:a:0 -vn`) as mono 16 kHz 32 kbps MP3. It splits that into `chunk_seconds` parts (10 min each) at the cut points from `media.chunk_cuts`, which folds a last piece under 30 s into the previous one (a 600.02 s file used to end in a 2-ms piece that OpenAI rejects), and uses ffmpeg's segment list for each chunk's start time.
- Chunks are transcribed in parallel. A semaphore shared across the whole app caps concurrent uploads at `transcribe_concurrency`. The pipeline adds each chunk's start time to its segments' timestamps. The result is written to `transcript.json`, and the `audio/` folder is deleted after every run.
- `segments.split_long_segments` splits segments longer than 8 s into sentences and spreads the time over them by text length. It applies to timestamped models (whisper-1 through OpenRouter returns about one segment per 30 s) and to text-only pieces that weren't aligned. Without it, every key event in a segment got the segment's start time; a 10-min test gave four events all at 0:00:00.
- Transcription models without timestamps (`gpt-transcribe`; see `ai/openai_models.timestamp_mode`) get the audio in pieces cut at pauses (`media.extract_audio_at_pauses`, a `silencedetect` pass at −35 dB/0.3 s; `media.pause_cuts` takes the longest pause in reach, with ≥ 1.5 s pauses counted as equal and the one nearest the target winning). Each `AudioChunk` carries its pauses.
  - With an aligner, pieces are `pipeline.ALIGNED_PIECES` (60–180 s, target 120); without, `ESTIMATED_PIECES` (15–45 s). On the TTS test video, 15–45 s windows found no pause in reach and cut mid-sentence every 30 s.
  - **Alignment** (`Aligner` in `interfaces.py`, `ai/whisperx_impl.py` is the only module importing whisperx/torch/nltk, `ai.make_aligner`, tests override `pipeline.aligner_factory`): each piece's text goes to `whisperx.align` as **one segment spanning the whole piece**. whisperx crops the audio to each segment's start–end and aligns only inside it, so per-sentence windows estimated from text length (as in whisperx examples) misplace sentences spoken outside them.
  - Before alignment, pauses ≥ 2 s are cut out (0.3 s margins next to speech) and times are mapped back (`alignment.CompactTimeline`, torch-free). The wav2vec2 model runs in 20 s windows with 1 s context (`_windowed`): self-attention is quadratic, and a 2-min single pass was 3× slower and used 3.4 GB. Model inference is ~93% of alignment time; int8 dynamic quantization was tried and rejected (+20% speed, 16% of frames changed).
  - Pieces are aligned as their text arrives, one at a time (`Pipeline._align_slot`), in a worker thread. A failed piece (`AlignmentError`, or any exception) falls back to estimated times; it never fails the recording. `Transcript.aligner` names the aligner; `approximate_times` is set if any piece was estimated.
  - Text the STT model invented (Whisper repeats text in silent 30-s windows; seen in the OpenRouter whisper-1 test transcript) aligns at > 35 chars/s with scores near 0 (`alignment.implausible`); it is logged, not removed.
  - The model (`wav2vec2_fairseq_base_ls960_asr_ls960.pth`, 360 MB) and NLTK `punkt_tab/english` live in `Settings.align_model_dir` (`DOMONO_ALIGN_MODEL_DIR`, else `<data_dir>/models`, downloaded on first use). `_use_punkt` sets `nltk.data.path` to that copy only; otherwise whisperx downloads every language into `~/nltk_data`. NLTK ≥ 3.10 refuses data directories that are group- or world-writable on POSIX, hence the chmod.
  - `make_client` in tests turns alignment off; the real aligner is exercised only by hand (a scratch run on real speech), since tests have no speech audio.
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
- **AI provider:** OpenAI API is the current target, used for STT, the LLM and video analysis. **Transcription, report generation and video analysis must sit behind internal interfaces**, so that another cloud platform or a locally hosted model can replace them without changes to the rest of the app. Do not let provider SDK calls leak outside those adapters.
- **Storage:** recordings, transcripts and reports are kept in local OS file storage. There is no database or server-side storage.
- **Packaging:** an unsigned Windows 11 x64 installer. Other operating systems are out of scope. The installer is built **on Linux**:
  - electron-builder produces the NSIS installer and uses Wine only for rcedit.
  - The backend is **not** frozen with PyInstaller, which can't cross-compile. It ships with the Windows embeddable Python plus `win_amd64` wheels fetched by `pip download --platform win_amd64`.
  - `ffmpeg.exe` is bundled.
  - When packaged, Electron runs `resources/python/python.exe` with working directory `resources/backend`.

### AI providers (implemented)

- `backend/app/ai/interfaces.py` defines `Transcriber`, `Segment`, `Transcript`, and `AIError`. An `AIError` message is shown to the user as-is.
- `ai/openai_impl.py` is the only module that imports `openai`. It maps SDK exceptions to `AIError`. The SDK itself retries 429s, 5xx responses and connection errors.
- **OpenRouter** is the second cloud provider. It reuses the same adapter classes with `openrouter=True` (`_Adapter`):
  - The base URL is `https://openrouter.ai/api/v1`, or `DOMONO_OPENROUTER_BASE_URL`.
  - It offers the same model list, sent as `openai/<id>` (`openai_models.openrouter_model`); ids that already contain `/` pass through. `timestamp_mode` strips the vendor prefix.
  - Every request sends `provider: {"data_collection": "deny"}`. In the multipart transcription request, OpenRouter options are form fields, with nested objects as JSON strings.
  - Transcription uses `verbose_json` for segment times. The diarize model gets `diarize=true` instead of `diarized_json`, which OpenRouter doesn't have.
  - `max_chunk_seconds = 300`, because OpenRouter waits at most 60 s upstream. The pipeline caps `chunk_seconds` with the transcriber's optional `max_chunk_seconds`.
- Provider selection:
  - `Settings.cloud_provider` (`openai`/`openrouter`) is saved in `settings.json` like the models.
  - `Settings.ai_provider == "fake"` (env) overrides it; `Settings.provider` is the provider actually in use, and `Settings.api_key` is the key of the chosen provider.
  - Each provider has its own key: `openai_api_key`/`openrouter_api_key`, set with `PUT /settings/api-key {api_key, provider}`.
  - Electron stores the keys as `userData/<provider>-key.bin` and pushes both at startup.
- `ai/fake_impl.py` produces placeholder segments with no network access.
- Dependencies: `whisperx` is installed with only its alignment path. `tool.uv.override-dependencies` gives its ASR/diarization/video dependencies a never-true marker, and `torch`/`torchaudio` are direct dependencies so `tool.uv.sources` can take them from the CPU index on Linux (`tool.uv.sources` only applies to direct dependencies; PyPI's Linux torch pulls in GBs of CUDA). Windows uses PyPI's torch, which is CPU-only.
- `ai.make_transcriber(settings)` (and the other factories) picks the provider. Tests override it through `app.state.pipeline.transcriber_factory`.
- These environment variables are read by `config.Settings`:
  - `DOMONO_AI_PROVIDER`: `openai` (default) or `openrouter` sets the default provider; `fake` is for demos with no key and wins over the saved provider.
  - `DOMONO_OPENROUTER_BASE_URL`: for example a local mock.
  - `DOMONO_OPENAI_BASE_URL`: for example a US data-residency endpoint, or a local mock.
  - `DOMONO_TRANSCRIPTION_MODEL`: default `whisper-1` (deprecated by OpenAI, shuts down 2027-02-26).
  - `DOMONO_VIDEO_MODEL` (default `gpt-6-luna`), `DOMONO_VIDEO_ANALYSIS` (`0` turns it off), `DOMONO_VIDEO_DETAIL` (image `detail`, default `high`).
  - `DOMONO_ALIGNMENT` (`0` turns WhisperX alignment off; also a saved setting, `alignment_enabled`), `DOMONO_ALIGN_MODEL_DIR` (Electron sets it to `resources/models` when packaged).
  - These only set **defaults**: the models and the video analysis switch chosen in Settings are saved to `<data_dir>/settings.json` (`Settings.load_user_settings`, `PUT /settings`) and win over the env vars. The Settings dialog lists the models in `ai/openai_models.py`, and any other model id can be typed in.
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
- `Segment.speaker` is set only by `gpt-4o-transcribe-diarize` (`diarized_json`); `transcript_lines` prints it as `Speaker A: …`.

### Video analysis

- **Privacy rule (changes the SOW's "audio only"):** with Video analysis on (the default), downscaled JPEG **still frames** are sent to the vision model. The video stream itself is never uploaded. With it off, no frame leaves the machine; keep both paths working (`Pipeline.wants_video`).
- Frame sampling, `media.sample_frames`, one ffmpeg process per `video_part_seconds` (10 min) part, up to `video_decode_concurrency` at once (app-wide semaphore). The filter chain is `fps=2` → scale to ≤ 768 px (never up) → `mpdecimate` → `select`:
  - `mpdecimate` drops frames that look like the last kept one, which is what skips "nothing happens" stretches; its `max` gives a heartbeat frame every `max_gap_s` (30 s). The ffmpeg `scene` score is **not** used for this: it is built for cut detection, and a camera pan scores only 0.003 to 0.03.
  - `select` keeps at most one frame per `interval_s` (5 s), plus hard cuts (`scene` > 0.3) after 1 s.
  - Defaults come from `backend/scripts/frame_sampling_experiment.py` (run with `PYTHONPATH=.`). `still_hi` is 64×20: ffmpeg's default 64×12 let sensor noise through on small videos.
  - When key frames are at most 2.5 s apart (`media.keyframe_interval`), only key frames are decoded (`-skip_frame nokey`): about 4× faster, and parallel parts help it (220× → 460× realtime on the dev machine), while full decode is already multi-threaded (about 50× either way). A 4 h recording takes roughly 1 min (key frames) or 5 min (full decode) here. In this mode the cut threshold is 0.5, because key frames ~1 s apart make fast pans look like cuts.
- `video.py` (provider-agnostic): frames go to `VideoAnalyzer.analyze` in chronological batches of `video_batch_frames` (40) with the transcript around them as context. The model picks frames **by their label number** (`Frame N at H:MM:SS`), never by time; invalid numbers are dropped. `select_highlights` then keeps about one per 5 min (4 to 24), spaced apart, by importance; within an importance level the pick farthest from the chosen ones wins, since ties are common and earliest-first put all 24 of a 4-hour test in its first hour. The picked frames are copied to `highlights/`, and `video.json` records the result.
- `VideoDraft`/`HighlightDraft` are the Structured Outputs schema (same strict rules as `ReportDraft`). Vision prompt rules are in `ai/prompts.py`: describe only what is visible, never guess identities.
- The report prompt sees highlights as `[H:MM:SS] (video) …` lines among the speech. `Report.video_highlights` is the "Key video highlights" section. Edits may only change a highlight's description or remove it (`ReportEdit.video_highlights`, frames must already exist); removed frames are deleted on save.
- `GET /recordings/{id}/video` (Range requests, for seeking) and `GET /recordings/{id}/frames/{name}` also accept the token as `?token=`, because `<video>`/`<img>` can't send headers (`main.MEDIA_PATH`). Only these GET routes do. Uvicorn's access log is off so the token isn't logged. The renderer CSP allows `media-src`/`img-src` `http://127.0.0.1:*`.
- Electron's `video:openExternal` IPC opens a video the built-in player can't decode in the OS default player; the path comes from `GET /recordings/{id}/video-file`.
- The PDF embeds highlight frames as `data:` URIs fetched by the main process (`pdf.ts` `loadFrames`), since the print window has no network or scripts.
- The tests (`tests/conftest.py`) use the `fake` provider. `tests/test_openai_adapter.py` and `tests/test_video.py` exercise the real SDK path with an `httpx2.MockTransport`.
- The API keys (OpenAI and OpenRouter, one file each) are handled in `frontend/src/main/apiKey.ts`:
  - Each is encrypted with Electron `safeStorage` and stored at `userData/<provider>-key.bin`. In dev runs that is the real `~/.config/domono-incident-reports`, which may hold the user's real keys: check for existing `*.bin` files before a test, never overwrite them, and remove only test keys you added.
  - The Settings dialog's "OpenRouter usage" tab gets the key's spending from `GET /api/v1/key`. The **main process** makes this call (`src/main/openrouterUsage.ts`, IPC `openrouter:keyUsage`, honouring `DOMONO_OPENROUTER_BASE_URL`) and passes only the usage fields to the renderer, never the key.
  - The main process pushes it to the backend at startup and on every change (`PUT /settings/api-key`). The backend keeps it in memory only.
  - The renderer can set or remove the key, but it can never read it back. It only sees `hasKey` and the last 4 characters.

### Report editing and PDF

- `PUT /recordings/{id}/report` takes a `ReportEdit` (all sections, including the video highlights) and is allowed only when the recording is `ready`.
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
- The app icon (`frontend/build/icon.ico`/`icon.png`, `frontend/resources/icon.png`) and the transparent header/PDF logo (`frontend/resources/logo.png`, plus a full-size `assets/DOMONO_Logo_transparent.png`) are generated from `assets/DOMONO_Logo.png` by `scripts/make-icons.py` (`uv run --no-project --with pillow python scripts/make-icons.py`); edit the script, not the PNGs.
- Downloads are cached in `build/cache` and checked against the SHA-256 hashes pinned in the script.
- The NSIS step runs a **32-bit** stub under Wine to generate the uninstaller, so the system Wine needs i386 support: `sudo dpkg --add-architecture i386 && sudo apt update && sudo apt install wine32:i386`. electron-builder's `toolsets.wine: 1.0.1` bundle is broken on Linux, because it ships no Windows DLLs.
- `python312._pth` replaces `sys.path` entirely, and the working directory is **not** included. That's why it lists `..\backend` explicitly.
- Bytecode is precompiled with `unchecked-hash` .pyc files, which Python uses without checking the source. Always re-stage after changing backend code; never patch the `.py` files in `build/win` by hand.
- The build ships the alignment model and English Punkt data in `build/win/models` → `resources/models` (pinned SHA-256), and deletes torch's `.lib` files and `include/` (~0.9 GB, only for compiling extensions); the Python folder is ~880 MB.
- torch cannot be smoke-tested under Wine: its Intel OpenMP runtime calls `GetNumaNodeProcessorMaskEx`, which Wine doesn't implement, and with `KMP_AFFINITY=disabled` the import hangs. Test alignment on real Windows. The Windows dependency set was checked statically (every installed package's requirements, evaluated for win32, are present except the deliberately dropped ones).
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
3. The audio track is extracted. **Only the audio, and (with Video analysis on) downscaled still frames, are sent to the cloud, never the video stream.** Connections must be encrypted.
4. STT produces a transcript.
5. An LLM extracts the report.
6. The transcript and report are saved locally.
7. The user edits and saves the report, then exports it to PDF.

### Report content

The report has the four SOW sections, plus "Key video highlights" (frames with time and description) between key events and participants:
- a brief description of the incident
- key events with time markers
- participants mentioned in the recording
- the full transcript text

There are no predefined incident types and no customer-specific templates; both are explicitly out of scope.

### Constraints that affect implementation

- Recordings can be **up to 4 hours** long. A keyless 4-hour test of the real backend against a mock OpenAI server (README, "4-hour test") took 1.5 min of local work, 10.4 min with simulated API latency, 1.2 GB peak memory. Anything over 15 minutes may be processed in sequential transcript windows: extract from each window, then merge into one report. Also plan for STT upload size and duration limits (chunk the audio).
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
