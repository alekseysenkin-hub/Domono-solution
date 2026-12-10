"""Prompts for report generation and video analysis, shared by any chat-model provider."""

import json

from .interfaces import ReportDraft

_RULES = """\
You draft incident reports for security staff from transcripts of body-worn camera audio.
The transcript was produced by speech recognition and may contain recognition errors. Speaker
labels ("Speaker A:"), when present, are automatic guesses. Each line starts with a time marker
[H:MM:SS] from the start of the recording. Lines marked "(video)" are not speech: they describe
what a camera frame at that time shows.

Rules:
- Use only what is said in the transcript and shown in the (video) lines. Do not invent names,
  motives, outcomes or details.
  If something is unclear, say so plainly ("an unidentified person", "apparently").
- Neutral, factual, past tense, plain English. No legal conclusions.
- incident_summary: 3 to 6 sentences on what happened, who was involved and how it ended.
- key_events: the significant moments in chronological order. time is copied exactly from the
  time marker of the line where the event starts (format H:MM:SS). description is one sentence.
  Skip small talk and repetition.
- participants: every distinct person or party mentioned or speaking: name if stated, otherwise
  role (for example "Security officer (camera wearer)", "Store manager", "Unidentified man").
  description says who they are and what they did. Do not list the same person twice.
- Do not repeat the (video) lines as key events unless they matter to the incident; the report
  shows them separately. If there is no speech, describe the incident from the (video) lines.
- If the transcript contains no incident (for example only background noise or small talk),
  say so in incident_summary and return empty lists."""


def extract_messages(transcript: str, part: int, parts: int) -> list[dict]:
    scope = (
        "the full recording"
        if parts == 1
        else f"part {part} of {parts} of a longer recording; other parts are handled separately"
    )
    return [
        {"role": "system", "content": _RULES},
        {"role": "user", "content": f"Transcript of {scope}:\n\n{transcript}"},
    ]


def merge_messages(partials: list[ReportDraft]) -> list[dict]:
    parts = json.dumps([p.model_dump() for p in partials], indent=1)
    return [
        {"role": "system", "content": _RULES},
        {
            "role": "user",
            "content": (
                "A long recording was split into consecutive parts and a draft report was "
                "written for each part. Merge them into one report for the whole recording:\n"
                "- incident_summary: rewrite as one coherent summary of the whole incident.\n"
                "- key_events: keep the significant ones, drop duplicates, keep their times, "
                "chronological order.\n"
                "- participants: merge entries that are clearly the same person; keep names.\n\n"
                f"Drafts in order:\n{parts}"
            ),
        },
    ]


_VIDEO_RULES = """\
You review frames from a security officer's body-worn camera to pick the key moments for an
incident report. Each image is preceded by its label "Frame N at H:MM:SS" (time from the start
of the recording). Frames are a few seconds apart; stretches where nothing changed were skipped.

Rules:
- highlights: pick at most {limit} frames that best show what happens: people arriving or
  leaving, interactions, confrontations, injuries, damage, objects handed over or found, changes
  of location. When nothing notable happens, pick the one frame that best shows the scene.
- frame: the N of the chosen frame's label. Never invent frame numbers.
- importance: 1 (routine scene) to 5 (critical to the incident).
- description: one or two factual sentences on what is visible at that moment, in plain English,
  present tense. Describe people by role or appearance (for example "a man in a red jacket",
  "the officer's hand"), never guess identities, names, age or ethnicity, and do not recognize
  faces. Say so when the image is dark, blurred or blocked. No speculation about intent.
- The transcript lines, when given, are the audio around these frames; use them only to
  understand the scene, and describe only what the frame shows."""


def video_limit(frames: int) -> int:
    return max(2, frames // 4)


def video_system(frames: int) -> str:
    return _VIDEO_RULES.format(limit=video_limit(frames))


def video_intro(context: str, part: int, parts: int) -> str:
    scope = "the recording" if parts == 1 else f"batch {part} of {parts} of a longer recording"
    audio = f"Transcript around these frames:\n{context}" if context else "No speech here."
    return f"Frames from {scope}.\n\n{audio}"
