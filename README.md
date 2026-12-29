# DOMONO Incident Reports

A prototype Windows desktop app for DOMONO body-worn camera recordings. Security staff import a
recording from the camera (mounted over USB as a drive). The app transcribes the audio, picks and
describes key moments in the video, and drafts a structured incident report. Staff review and edit
the report, then export it to PDF.

The app is an Electron shell with a React UI and a local Python (FastAPI) backend. Everything is
stored on the user's machine. Speech-to-text, the language model and video analysis are provided
by OpenAI models, called either through the OpenAI API or through OpenRouter (chosen in
Settings). They sit behind internal interfaces, so another provider can be swapped in.

- [Using the app](#using-the-app)
- [What is sent to the cloud](#what-is-sent-to-the-cloud)
- [Processing workflow](#processing-workflow)
  - [Import](#1-import)
  - [Audio: transcription](#2-audio-transcription)
  - [Video: key highlights](#3-video-key-highlights)
  - [Report generation](#4-report-generation)
  - [Editing and PDF export](#5-editing-and-pdf-export)
- [Edge cases](#edge-cases)
- [Settings and models](#settings-and-models)
- [Development](#development)
- [Building the Windows installer](#building-the-windows-installer)
- [Repository layout](#repository-layout)

## Using the app

1. Install with `domono-incident-reports-1.0.0-setup.exe`. It is a per-user install that does
   not need admin rights. The installer is unsigned, so Windows SmartScreen asks for
   confirmation.
2. Open **Settings**, choose the AI provider (OpenAI or OpenRouter), enter that provider's API
   key, and choose the models if the defaults don't suit.
3. Drag video files onto the window, or click **Browse…**. Files can come straight from the
   mounted camera drive.
4. Each recording goes through *Importing → Extracting audio → Transcribing → Analyzing video →
   Generating report → Ready*. Progress is shown in the list.
5. **Open** a recording. It has three tabs:
   - **Report:** the editable draft, including Key video highlights.
   - **Transcript:** time-stamped lines; clicking a time plays the video from there.
   - **Video:** the player and the highlight thumbnails.
6. Edit the report, click **Save** (or press Ctrl+S), then **Export PDF**.

The report is an AI-generated draft and the app says so on screen and in the PDF. It must be
reviewed against the recording before it is used.

## What is sent to the cloud

| Data | Sent to the AI provider? |
| --- | --- |
| The video file / video stream | **Never** |
| Audio track | Yes: mono 16 kHz MP3 pieces, for transcription |
| Still frames from the video | Only while **Video analysis** is on (the default): JPEGs of at most 768 px, about one frame every 5 s at most |
| Transcript text, frame descriptions | Yes, to the report model |
| Reports, edits, PDFs | No, they stay on the machine |
| Timestamp alignment (WhisperX) | No: it runs on this computer, on the audio pieces already extracted |

All requests use HTTPS. Turning **Video analysis** off in Settings means no frame ever leaves the
machine, and reports have no video highlights. Sending frames goes beyond the original SOW
wording ("only the audio is sent"), so it was made a switch.

The OpenAI API does not train on API data by default. For zero data retention or US data
residency, configure the OpenAI project/organization. A US endpoint can be set with
`DOMONO_OPENAI_BASE_URL`.

With **OpenRouter**, requests go to openrouter.ai, which forwards them to a provider serving the
chosen model. Every request asks OpenRouter to use only providers that don't store or train on
the data (`provider.data_collection: "deny"`). Zero data retention and the account's own logging
settings are configured in the OpenRouter account.

## Processing workflow

All processing runs in the local backend as one background job per recording. The job state is
saved in `meta.json`, and every intermediate result is a file in the recording's folder:

```
%APPDATA%\DomonoReports\                 (~/.local/share/DomonoReports on Linux)
  settings.json                          models and the video analysis switch
  recordings\<id>\
    meta.json                            name, duration, has_audio/has_video, status, progress, error
    video.<ext>                          copy of the imported file
    transcript.json                      speech-to-text result
    video.json                           video analysis result (highlights)
    highlights\h001.jpg ...              frames used in the report
    report.json                          the report, including the user's edits
    audio\, frames\                      temporary; deleted after every run
```

```
            ┌─ extract audio ─> transcribe pieces (≤4 in parallel) ─> transcript.json ─┐
import ─────┤                                                                          ├─> analyze frames ─> video.json ─> draft report ─> report.json
            └─ sample frames (10-min parts, ≤4 in parallel) ───────────────────────────┘    (vision model, uses the transcript as context)
```

Frame sampling is CPU work and transcription is network work, so both run at the same time.
Analysis of the frames starts once both are done, because the transcript gives the vision model
context.

### 1. Import

- `ffprobe` checks the file synchronously, before anything is copied. It must be a readable
  media file with an audio track, or with a video track when Video analysis is on.
- The file is copied into the recording folder through a `.part` file. Progress is reported
  while it copies, and the file is renamed only when the copy is complete.
- Once the copy is done, processing starts automatically.

### 2. Audio: transcription

1. **Extraction:** ffmpeg takes only the first audio track (`-map 0:a:0 -vn`) and converts it to
   mono 16 kHz 32 kbps MP3. The video stream is dropped at this step.
2. **Splitting** depends on what the transcription model returns:

   | Model type | Example | How audio is split | Timestamps |
   | --- | --- | --- | --- |
   | Segment timestamps | `whisper-1` (default) | 10-minute pieces (~2.4 MB, well under OpenAI's 25 MB limit) | Exact, per segment |
   | Diarized segments | `gpt-4o-transcribe-diarize` | 10-minute pieces | Exact, with speaker labels ("Speaker A") |
   | Text only | `gpt-transcribe` | Pieces **cut at pauses** (an ffmpeg `silencedetect` pass): 1–3 min with timestamp alignment on (the default), 15–45 s with it off | With alignment: exact, per sentence, found in the audio on this computer. Without: estimated within ~30 s |

   Cutting at pauses keeps words from being split between two pieces, and no speech crosses a
   cut. The longest pause in reach is used (pauses of 1.5 s or more count as equally good, and
   then the one nearest the target length wins). When there is no pause within reach, the cut
   falls at the target length (2 min, or 30 s).
3. **Transcription:** pieces are sent in parallel, at most 4 requests at a time across the
   whole app. Each segment's time is shifted by its piece's start, so times refer to the whole
   recording. The result is saved to `transcript.json`.
4. **Timestamp alignment (text-only models):** a text-only model returns one text per piece.
   [WhisperX](https://github.com/m-bain/whisperX) forced alignment then finds where each sentence
   of that text is spoken in the piece's audio, on this computer (nothing is sent):
   - Each piece goes to `whisperx.align` as **one segment** spanning the whole piece. whisperx
     only searches a segment's own start–end window, so per-sentence windows guessed from text
     length would miss sentences spoken outside them; pause-cut pieces always contain their
     text. whisperx splits the text into sentences (NLTK Punkt) and returns each one's start
     and end.
   - Pauses of 2 s or more are cut out of the audio first (keeping 0.3 s next to speech), and
     the times are mapped back. The model's cost grows with the audio it gets, and body-worn
     camera recordings are mostly not speech.
   - The wav2vec2 model (torchaudio `WAV2VEC2_ASR_BASE_960H`, 360 MB, English) runs on the CPU
     in 20-second windows with 1 s of context on each side. Its self-attention cost grows with
     the square of the input length, so a 2-minute input in one pass was 3 times slower and
     needed 3.4 GB of memory.
   - Each piece is aligned as soon as its text arrives, one piece at a time, while the others
     are still being transcribed.
   - Sentences "aligned" at more than 35 characters/s with a very low score were not found in
     the audio (text the speech model invented, or speech drowned out by noise). They are kept,
     and the log reports them.
   - If alignment fails for a piece (or is off), that piece's times are estimated: the piece's
     span is shared out over its sentences by text length. `approximate_times` is then set, and
     the Transcript tab shows a note.

   Measured on the dev machine (14 cores) with a 10-minute test recording containing about 4.5
   minutes of speech: alignment took 37 s, and the sentences of the 10 repeated tellings got the
   same offsets within each telling to about 0.02 s. Expect roughly 5 to 15 minutes per hour of
   speech, depending on the processor.

### 3. Video: key highlights

**Frame sampling.** Sending every frame is far too expensive (a 4-hour recording at 30 fps has
432,000 frames), so the app keeps only frames that show something new:

1. The timeline is split into **10-minute parts**. One ffmpeg process per part runs, up to 4 at
   a time (and at most half the CPU cores).
2. Each part goes through this filter chain:
   - `fps=2`: look at 2 frames per second.
   - `scale`: reduce the longest side to **768 px**. Smaller videos are never enlarged.
   - `mpdecimate`: **skip what doesn't change.** A frame is dropped when it looks like the last
     kept frame. Camera noise and compression flicker don't count as change; real movement
     does. When nothing changes, a heartbeat frame is still kept every **30 s**.
   - `select`: keep at most **one frame per 5 s**. A hard cut (ffmpeg scene score > 0.3) is
     kept already 1 s after the previous frame.
3. **Fast path:** if the video has a keyframe at least every 2.5 s, which is typical for
   cameras, only keyframes are decoded (`-skip_frame nokey`). This is about 4× faster with the
   same result at a 5 s interval. Keyframes are about 1 s apart, so a fast pan between two of
   them can look like a cut; in this mode the cut threshold is raised to 0.5.

These settings were chosen by measurement. `backend/scripts/frame_sampling_experiment.py`
compares settings on generated clips (a still noisy scene with one brief event, constant motion,
a camera pan, hard cuts, a 20-minute 1080p clip) and on real files. Findings:

- ffmpeg's `scene` score cannot tell "nothing happens" from "the camera is panning": pans
  scored only 0.003 to 0.03. It is used only to catch cuts.
- `mpdecimate`'s default sensitivity let camera noise through on small videos, so the
  threshold was raised (`still_hi` 64×20). Real movement still passed at every level tested.
- Running parts in parallel speeds up keyframe-only decoding a lot (220× → 460× realtime on the
  dev machine) but barely changes full decoding, which ffmpeg already multi-threads (about 50×).
- On the dev machine, sampling a 4-hour recording takes about 1 minute with keyframes and about
  5 minutes with full decoding. A typical office PC will be slower.
- The upper bound is about 2,880 frames for 4 hours; scenes with little change produce far
  fewer.

**Analysis.**

1. Frames go to the vision model (default `gpt-6-luna`) in chronological batches of up to 40,
   at most 4 requests at a time. Each image is labelled `Frame N at H:MM:SS`. The transcript
   lines from 30 s before to 30 s after the batch are sent with it as context.
2. The model answers with Structured Outputs (a strict JSON schema). For each moment it picks,
   it gives the **frame number**, an importance from 1 to 5, and a factual description.
   - It refers to frames by number, never by time, so it cannot invent a timestamp.
   - The prompt forbids guessing identities, names, age or ethnicity, and asks it to say when
     an image is unclear.
3. **Selection** is local and deterministic. The app keeps about **one highlight per 5 minutes
   (at least 4, at most 24)**, the most important first, keeping chosen frames apart (20 s, or
   less for short clips). Among picks of equal importance, the one farthest from those already
   chosen wins, so a long recording gets highlights from its whole length, not only its first
   hour (importance is only 1 to 5, so ties are common). The result is sorted by time.
4. The chosen frames are copied to `highlights/`, and `video.json` is written. The other frames
   are deleted.

### 4. Report generation

- The report model reads the transcript lines (`[H:MM:SS] text`, with `Speaker X:` when
  available). The highlights are mixed in, in time order, as `[H:MM:SS] (video) description`
  lines, so the summary can draw on what was seen as well as what was said.
- Recordings longer than 15 minutes are drafted in **15-minute windows** in parallel. One merge
  call then combines the drafts: it de-duplicates events and participants and writes one
  summary. A short recording takes a single call.
- The model returns Structured Outputs with three fields: `incident_summary`, `key_events` (with
  `H:MM:SS` times copied from the markers) and `participants`.
- These parts are added locally, never by the LLM:
  - `transcript_text` is built from the transcript.
  - `video_highlights` comes from the analysis step.

The report sections are:

1. Incident summary
2. Key events (with times)
3. Key video highlights (frame, time, description)
4. Participants
5. Full transcript

### 5. Editing and PDF export

- Everything in the report is editable:
  - summary text
  - key events: add, remove, reorder, sort by time; times are validated as `H:MM:SS` or `M:SS`
  - participants
  - the report's copy of the transcript
- Video highlights can be re-described or removed, but their time and image cannot be changed.
  A removed highlight's image is deleted when the report is saved.
- `transcript.json` is never changed by edits.
- **Export PDF** saves unsaved edits first. The Electron main process then renders a US Letter
  PDF with page numbers and a sign-off block, with the highlight images embedded. Every value
  is HTML-escaped. The PDF is rendered in a hidden, sandboxed window with JavaScript disabled
  and no network access.

## Edge cases

### Import

| Situation | What happens |
| --- | --- |
| Path doesn't exist / file isn't media | Rejected at once: "File not found" / "Not a readable media file". Nothing is created. |
| Video with **no audio track** | Accepted if Video analysis is on: there is no transcription step, the transcript is empty ("This recording has no audio track"), and the report is drafted from the video highlights. With Video analysis off, it is rejected with a hint to turn it on. |
| Audio-only file (no video track) | Accepted. No frames are sampled, the report has no highlights, and the Video tab says there is no video track. |
| Neither audio nor video | Rejected. |
| The same file **imported again** (any name or folder) | Not imported. A notice names the existing recording, with **Open existing**, **Import again** (a second, fully processed copy; the first is kept) and **Skip**. Files are matched by size plus a SHA-256 of 4 MiB at the start, middle and end, so the check takes a moment even for a 4-hour file. Recordings imported before this check are matched by their stored copy. |
| Recording deleted while it is being copied | The copy stops, and the partial file and folder are removed. |
| Copy fails (disk full, drive unplugged) | The recording is marked **Failed** with "Copy failed: …". It must be deleted and imported again; Retry refuses a recording whose video wasn't copied completely. |

### Transcription

| Situation | What happens |
| --- | --- |
| No API key | The job fails before any work, with "No OpenAI API key is set. Add it in Settings, then click Retry." (or "No OpenRouter API key…") |
| Wrong key | "OpenAI rejected the API key. Check it in Settings, then click Retry." (messages name OpenRouter when it is the provider) |
| No internet / timeout | The SDK retries connection errors, timeouts, 429 and 5xx responses up to 4 times with backoff (10-minute request timeout). After that: "Could not reach OpenAI. Check the internet connection, then click Retry." |
| Rate limit or quota | "OpenAI rate limit or quota exceeded: …" |
| One piece fails | The other pieces are cancelled and the recording fails with that error. Nothing is saved, so a Retry transcribes again. |
| Silence / no speech | An empty transcript. If there are no highlights either, the report says no speech was detected and the LLM is **not** called. |
| Very long recording (up to 4 h) | 24 pieces of 10 min (or ~120 pieces of 1–3 min for text-only models with alignment; ~480 of ~30 s without), transcribed 4 at a time. |
| No pause in reach (text-only models) | The piece is cut at the target length (2 min, or 30 s without alignment). |
| Alignment model missing or fails to load (for example, offline in a dev run) | Times are estimated as without alignment; loading is tried again after 5 minutes. A failed alignment never fails the recording. |
| Text-only model invents text in a silent piece | Alignment squeezes it into the piece at an impossible speaking rate with a near-zero score; the log reports it. |
| Recording just over a multiple of 10 min (e.g. 600.02 s) | A last piece shorter than 30 s is added to the previous one. A piece of a few milliseconds would be rejected by OpenAI (minimum 0.1 s), and Whisper tends to invent text for very short audio. Text-only models never get a last piece shorter than 15 s. |
| Model without timestamps | With alignment: exact per sentence. Without it (or where it failed): approximate (within ~30 s), and the Transcript tab says so. |

### Video analysis

| Situation | What happens |
| --- | --- |
| Video analysis switched off | No frames are sampled or sent. The highlights section says there are none. Turning it on later applies to recordings imported or retried from then on; a **Ready** recording is not reprocessed. |
| Static scene (camera on a table) | Only a heartbeat frame every 30 s, plus the moment anything changes. |
| Camera moving all the time | One frame every 5 s. Only hard cuts can add frames in between (at most one per second). |
| Low light, sensor noise | Ignored by the change detection, so noise doesn't cause extra frames. |
| Sudden change (lights on, camera uncovered) | Caught within about 1 s. |
| Video smaller than 768 px | Used at its own size, never enlarged. |
| Last part shorter than 30 s | Merged into the previous part. |
| Unknown or zero duration | Sampled as one part, without a length limit. |
| Model returns a frame number that doesn't exist, or an empty description | That item is ignored. |
| Model refuses, the answer is cut off, or the content filter blocks it | The recording fails with a clear message ("declined", "cut off", "content filter"). The transcript is kept, so Retry repeats only the video step. |
| No frames could be sampled | The report has no highlights; this is not an error. |
| Transcription fails while frames are being sampled | ffmpeg is stopped before temporary files are deleted. |

### Report generation

| Situation | What happens |
| --- | --- |
| No speech and no highlights | A fixed "no speech was detected" summary; no LLM call. |
| No speech but highlights exist | The report is drafted from the `(video)` lines. |
| A window draft fails | The other windows are cancelled. The recording fails, keeping `transcript.json` and `video.json`, so Retry only redrafts the report. |
| Video and audio disagree (wrong file pairing, for example) | The model is told to use only what is said and shown; it may note the inconsistency in the summary. |

### Jobs, retry and storage

| Situation | What happens |
| --- | --- |
| **Retry** on a failed recording | Resumes at the first missing step: transcription if there is no `transcript.json`, then video analysis if there is no `video.json` (and the switch is on), then the report. Steps already done are never paid for twice. |
| Retry on a **Ready** recording | Refused, so the user's edits are not overwritten. |
| Retry while a job is running | Refused (409). Double clicks cannot start two jobs. |
| App closed or crashed mid-job | On the next start the recording is marked **Failed: Interrupted**, and Retry resumes as above. The backend exits by itself when the app dies, so there are no orphaned processes. |
| Recording deleted mid-job | The job notices, stops ffmpeg or skips the remaining requests, and removes the folder. On Windows, files still open are removed once they are closed. |
| Several recordings imported at once | They share the global limits: 4 transcription requests, 4 LLM/vision requests, and the decoding slots. The app's load doesn't grow with the number of imports. |
| Settings changed during a job | The running job keeps the models it started with; the change applies to the next run. |

### Playback and PDF

| Situation | What happens |
| --- | --- |
| Codec the built-in player can't decode (for example HEVC without hardware support) | The Video tab offers **Open in the default video player**. |
| Seeking | The backend serves the video with HTTP range requests. |
| Highlight image missing at PDF time | The PDF shows "Image unavailable" in its place. |
| Unsaved edits when exporting | They are saved first. A validation error (bad event time) stops the export. |
| Text with HTML or special characters | Escaped in the PDF. |

## 4-hour test

A keyless end-to-end run of the real backend against a local mock of the OpenAI API, done on the
dev machine (14 cores, 46 GB RAM).

**Test file.** A 4-hour, 1080p30 H.264 file, 7.8 GB, with a key frame every second and mono
AAC audio. It is a 10-minute clip repeated 24 times. Each clip has 3 minutes of a static noisy
scene, 4 minutes of constant motion and 3 minutes of real camera footage. There is speech for
about 27 s in every minute.

**Results**

| Measure | Value |
| --- | --- |
| Local processing only (mock answers instantly) | **1.5 min**: import 3 s (copy), audio extraction and frame sampling in parallel 80 s, the rest under 10 s |
| With simulated API latency (assumed: STT 30 s per 10-min piece, 15 s per vision request, 25 s per report window, 40 s for the merge) | **10.4 min**: import 3 s, audio extraction 84 s, transcription 180 s, video analysis 215 s, report 142 s |
| Speech-to-text uploads | 24 MP3 pieces, at most 2.3 MB each |
| Frames sampled | 2,136 (out of 432,000 video frames), JPEG 20 KB on average |
| Vision requests | 54, 16 to 40 frames each |
| Report requests | 16 window drafts + 1 merge; longest prompt 25,000 characters |
| Highlights | 24, spread from 0:07 to 3:58 |
| Peak memory | 1.2 GB in total (backend 120 MB; the rest is up to 5 ffmpeg processes) |
| Peak temporary disk | audio 55 MB, frames 41 MB; both deleted at the end. The imported copy of the video needs as much space as the original. |
| CPU | about 9.5 CPU-minutes, almost all in ffmpeg |

With real OpenAI latencies the total depends mostly on the API, but it should stay within the
10 to 30 minute target. Steps run one after another: video analysis waits for the transcript, and
it is used as context. Starting vision requests during transcription would save a few minutes.

The test found two bugs, both now fixed and covered by tests:
- A recording just over 10 minutes long ended in a 2-ms audio piece (see the transcription edge
  cases).
- With equal importance scores, all 24 highlights came from the first hour.

## Settings and models

Settings are stored per Windows user. The API key is encrypted with Windows DPAPI through
Electron `safeStorage`, in the app's user data folder. It is given to the backend in memory only,
and the UI can never read it back.

| Setting | Default | Options in the list (any other model id can be typed in) |
| --- | --- | --- |
| AI provider | OpenAI | OpenAI, OpenRouter (each with its own key) |
| Transcription model | `whisper-1` | `whisper-1`, `gpt-transcribe`, `gpt-4o-transcribe-diarize` |
| Report model | `gpt-5.4-mini` | `gpt-5.4-mini`, `gpt-6-luna`, `gpt-6-sol` |
| Video analysis model | `gpt-6-luna` | `gpt-6-luna`, `gpt-6-sol`, `gpt-5.4-mini` |
| Video analysis | On | On / off |
| Timestamp alignment (WhisperX, local) | On | On / off; used only with text-only transcription models |

> **Model deprecation:** OpenAI shuts down `whisper-1`, `gpt-4o-transcribe`,
> `gpt-4o-mini-transcribe` and `gpt-4o-transcribe-diarize` on **2027-02-26**. Its recommended
> `gpt-transcribe` returns no timestamps; with timestamp alignment on, the app finds each
> sentence's time in the audio itself (see [Audio](#2-audio-transcription)).

The **OpenRouter usage** tab in Settings shows what the saved OpenRouter key has spent:
- today, this week, this month and all time (USD; periods in UTC)
- its spending limit and the budget that blocks requests first
- free-model requests used today

The numbers come from OpenRouter's `GET /api/v1/key`, which the app calls with the stored key;
**Refresh** fetches them again. The account's total credit balance is not shown, because that
needs a management key.

Report and video models must support Structured Outputs. Video models must also accept image
input.

**OpenRouter** uses the same model list: the app requests `openai/<model id>` (for example
`openai/gpt-6-luna`). A custom id that already contains a `/` is sent as typed, so other vendors'
models on OpenRouter can be entered under "Other model…". Differences from the OpenAI API:

- Segment timestamps come from `verbose_json`. Speaker labels for the diarize model use
  OpenRouter's `diarize` flag, because OpenRouter has no `diarized_json`.
- Audio goes out in 5-minute pieces instead of 10, because OpenRouter waits at most 60 s for the
  upstream provider.
- Error messages name OpenRouter, and a 402 response says the account is out of credits.
- These requests were tested against a local mock only; `openai/gpt-transcribe`,
  `openai/gpt-4o-transcribe-diarize` and the GPT-6 models still need a check with a real
  OpenRouter key.

Environment variables set the defaults. Values saved in Settings take precedence.

| Variable | Purpose |
| --- | --- |
| `DOMONO_AI_PROVIDER` | `openai` (default) or `openrouter` set the default provider; `fake` is an offline demo mode with placeholder results and no network, which overrides the saved provider |
| `DOMONO_OPENAI_BASE_URL` | Alternative endpoint, for example a US data-residency URL or a local mock |
| `DOMONO_OPENROUTER_BASE_URL` | Alternative OpenRouter endpoint (default `https://openrouter.ai/api/v1`), for example a local mock |
| `DOMONO_TRANSCRIPTION_MODEL`, `DOMONO_REPORT_MODEL`, `DOMONO_VIDEO_MODEL` | Default models |
| `DOMONO_VIDEO_ANALYSIS` | `0` turns video analysis off by default |
| `DOMONO_VIDEO_DETAIL` | Image `detail` sent to the vision model (default `high`) |
| `DOMONO_ALIGNMENT` | `0` turns timestamp alignment off by default |
| `DOMONO_ALIGN_MODEL_DIR` | Folder with the alignment model and NLTK data. Packaged builds set it to the bundled `resources/models`; otherwise `<data dir>/models`, downloaded on first use (360 MB) |

## Development

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 22+, and ffmpeg/ffprobe
on `PATH`.

```bash
# Backend
cd backend
uv sync                 # creates backend/.venv (with CPU-only torch), which the Electron dev build runs
uv run pytest           # tests; `-m live` runs the opt-in tests against the real OpenAI API
uv run ruff check . && uv run ruff format .

# Frontend (also starts the backend)
cd frontend
npm install
npm run dev
npm run typecheck && npm run lint
```

- To try the app without a key, run `DOMONO_AI_PROVIDER=fake npm run dev`.
- Tests generate their media with ffmpeg and use the fake AI provider. A mocked HTTP transport
  exercises the real OpenAI SDK code.
- Warnings are treated as errors.
- To re-run the frame sampling measurements:

  ```bash
  cd backend && PYTHONPATH=. uv run python scripts/frame_sampling_experiment.py [video ...]
  ```

## Building the Windows installer

The installer is built on Linux:

```bash
scripts/build-win.sh            # or: cd frontend && npm run build:win
```

- **Output:** `frontend/dist/domono-incident-reports-1.0.0-setup.exe`.
- **What the script bundles:**
  - the Windows embeddable Python 3.12 with `win_amd64` wheels, instead of a frozen executable
  - ffmpeg 7.1.1 (gyan.dev "essentials" build, GPL)
  - the WhisperX alignment model (360 MB) and NLTK's English sentence-splitter data, in
    `resources/models`, so the installed app never downloads them
  - torch (CPU build) for the alignment, without its `.lib` files and C++ headers (~0.9 GB that
    only matter for compiling extensions): the Python folder is ~880 MB, most of it torch, packaged as NSIS by electron-builder
- **Requirements:** Wine with 32-bit support, used for the NSIS uninstaller step:
  `sudo dpkg --add-architecture i386 && sudo apt install wine32:i386`.
- **Downloads** are pinned by SHA-256 and cached in `build/cache`.

See `CLAUDE.md` for more build and testing details.

## Repository layout

```
backend/                 Python FastAPI backend
  app/api.py             HTTP routes
  app/pipeline.py        the processing job: audio ‖ frames → transcript → highlights → report
  app/media.py           ffmpeg: probe, audio extraction, pause cutting, frame sampling
  app/alignment.py       shortening audio for alignment and mapping times back (no torch)
  app/video.py           batching, highlight selection (provider-agnostic)
  app/report.py          windowing, merge, report model and edits (provider-agnostic)
  app/ai/                provider interfaces; OpenAI (also used for OpenRouter), WhisperX alignment and offline fake implementations; prompts
  scripts/               frame sampling experiment
  tests/
frontend/                Electron + React (electron-vite)
  src/main/              backend process, API key storage, PDF export
  src/renderer/          the UI: recordings list, report editor, transcript, video player
scripts/build-win.sh     Linux → Windows installer build
```
