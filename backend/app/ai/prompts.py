"""Prompts for report generation, shared by any chat-model provider."""

import json

from .interfaces import ReportDraft

_RULES = """\
You draft incident reports for security staff from transcripts of body-worn camera audio.
The transcript was produced by speech recognition: it has no speaker labels and may contain
recognition errors. Each line starts with a time marker [H:MM:SS] from the start of the recording.

Rules:
- Use only what is said in the transcript. Do not invent names, motives, outcomes or details.
  If something is unclear, say so plainly ("an unidentified person", "apparently").
- Neutral, factual, past tense, plain English. No legal conclusions.
- incident_summary: 3 to 6 sentences on what happened, who was involved and how it ended.
- key_events: the significant moments in chronological order. time is copied exactly from the
  time marker of the line where the event starts (format H:MM:SS). description is one sentence.
  Skip small talk and repetition.
- participants: every distinct person or party mentioned or speaking: name if stated, otherwise
  role (for example "Security officer (camera wearer)", "Store manager", "Unidentified man").
  description says who they are and what they did. Do not list the same person twice.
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
