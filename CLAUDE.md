# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository state

There is no code yet: no commits, build system, tests or linters. The only source of truth is the Statement of Work in `Copy of (no-finance, draft 17.11) Exhibit_SOW_Fix Price _US_Domono.docx.txt`. Read it before making scope or architecture decisions. When the code is scaffolded, add build, lint, test and packaging commands here.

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
- **Packaging:** an unsigned Windows 11 x64 installer. Other operating systems are out of scope.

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
