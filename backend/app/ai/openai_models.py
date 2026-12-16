"""OpenAI models offered in Settings. Any other model id can be typed in as a custom value.

The same list is used with OpenRouter, which serves OpenAI's models as "openai/<id>".
No SDK import here: the API serves this list to the UI.
"""

from typing import Literal

from pydantic import BaseModel

# How a transcription model reports time:
#   segments: verbose_json with per-segment timestamps
#   diarized: diarized_json, segments with speaker labels
#   text:     text only; the audio is cut into ~30 s pieces at pauses, each timed by its offset
TimestampMode = Literal["segments", "diarized", "text"]


class ModelOption(BaseModel):
    id: str
    label: str
    note: str = ""


TRANSCRIPTION_MODELS = [
    ModelOption(
        id="whisper-1",
        label="Whisper",
        note="Exact segment timestamps. Deprecated by OpenAI, shuts down on 2027-02-26.",
    ),
    ModelOption(
        id="gpt-transcribe",
        label="GPT Transcribe",
        note="OpenAI's recommended model. Returns no timestamps, so times are approximate "
        "(within about 30 seconds).",
    ),
    ModelOption(
        id="gpt-4o-transcribe-diarize",
        label="GPT-4o Transcribe Diarize",
        note="Segment timestamps with speaker labels. Deprecated, shuts down on 2027-02-26.",
    ),
]

REPORT_MODELS = [
    ModelOption(id="gpt-5.4-mini", label="GPT-5.4 mini"),
    ModelOption(id="gpt-6-luna", label="GPT-6 Luna", note="Fast and low cost."),
    ModelOption(id="gpt-6-sol", label="GPT-6 Sol", note="Stronger, about 20x the cost of Luna."),
]

VIDEO_MODELS = [
    ModelOption(id="gpt-6-luna", label="GPT-6 Luna", note="Fast and low cost."),
    ModelOption(id="gpt-6-sol", label="GPT-6 Sol", note="Stronger, about 20x the cost of Luna."),
    ModelOption(id="gpt-5.4-mini", label="GPT-5.4 mini"),
]


def openrouter_model(model: str) -> str:
    """OpenRouter id of a model: "gpt-6-luna" -> "openai/gpt-6-luna". An id that already names
    its vendor (custom ids such as "openai/gpt-6-sol") is sent as is."""
    return model if "/" in model else f"openai/{model}"


def timestamp_mode(model: str) -> TimestampMode:
    model = model.rsplit("/", 1)[-1]  # "openai/whisper-1" -> "whisper-1"
    if "diarize" in model:
        return "diarized"
    if model.startswith("whisper"):
        return "segments"
    return "text"
