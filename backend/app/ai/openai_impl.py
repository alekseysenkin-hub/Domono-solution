"""OpenAI adapter: the only module that imports the openai SDK."""

import base64
from pathlib import Path

import httpx2
import openai

from . import prompts
from .interfaces import (
    AIError,
    FrameRef,
    HighlightDraft,
    ReportDraft,
    Segment,
    VideoDraft,
)
from .openai_models import timestamp_mode


def _to_ai_error(e: openai.OpenAIError) -> AIError:
    if isinstance(e, openai.AuthenticationError):
        return AIError("OpenAI rejected the API key. Check it in Settings, then click Retry.")
    if isinstance(e, openai.PermissionDeniedError):
        return AIError(f"OpenAI denied access: {e.message}")
    if isinstance(e, openai.RateLimitError):
        return AIError(f"OpenAI rate limit or quota exceeded: {e.message}")
    if isinstance(e, openai.APITimeoutError | openai.APIConnectionError):
        return AIError("Could not reach OpenAI. Check the internet connection, then click Retry.")
    if isinstance(e, openai.APIStatusError):
        return AIError(f"OpenAI error {e.status_code}: {e.message}")
    return AIError(f"OpenAI error: {e}")


def _client(
    api_key: str, base_url: str | None, http_client: httpx2.AsyncClient | None, max_retries: int
) -> openai.AsyncOpenAI:
    # The SDK retries connection errors, 408/409/429 and 5xx with exponential backoff.
    return openai.AsyncOpenAI(
        api_key=api_key,
        base_url=base_url,
        http_client=http_client,
        max_retries=max_retries,
        timeout=600,
    )


class OpenAITranscriber:
    """Speech to text. How times are obtained depends on the model (see openai_models)."""

    def __init__(
        self,
        api_key: str,
        model: str = "whisper-1",
        base_url: str | None = None,
        http_client: httpx2.AsyncClient | None = None,
        max_retries: int = 4,
    ):
        self.model = model
        self.name = f"openai/{model}"
        self.mode = timestamp_mode(model)
        self.timestamps = self.mode != "text"
        self._client = _client(api_key, base_url, http_client, max_retries)

    async def transcribe(self, audio: Path) -> list[Segment]:
        file = (audio.name, audio.read_bytes())
        transcriptions = self._client.audio.transcriptions
        try:
            if self.mode == "segments":
                resp = await transcriptions.create(
                    model=self.model,
                    file=file,
                    language="en",
                    # verbose_json is what returns per-segment timestamps.
                    response_format="verbose_json",
                    timestamp_granularities=["segment"],
                )
                segments = [
                    Segment(start=s.start, end=s.end, text=s.text) for s in resp.segments or []
                ]
            elif self.mode == "diarized":
                resp = await transcriptions.create(
                    model=self.model,
                    file=file,
                    language="en",
                    response_format="diarized_json",
                    chunking_strategy="auto",  # required for audio longer than 30 s
                )
                segments = [
                    Segment(start=s.start, end=s.end, text=s.text, speaker=f"Speaker {s.speaker}")
                    for s in resp.segments or []
                ]
            else:
                resp = await transcriptions.create(
                    model=self.model, file=file, language="en", response_format="json"
                )
                segments = [Segment(start=0.0, end=0.0, text=resp.text)]
        except openai.OpenAIError as e:
            raise _to_ai_error(e) from e
        return [
            seg.model_copy(update={"text": seg.text.strip()})
            for seg in segments
            if seg.text.strip()
        ]


class OpenAIReportGenerator:
    """Chat model with Structured Outputs: the reply is validated against ReportDraft."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        http_client: httpx2.AsyncClient | None = None,
        max_retries: int = 4,
    ):
        self.model = model
        self.name = f"openai/{model}"
        self._client = _client(api_key, base_url, http_client, max_retries)

    async def extract(self, transcript: str, part: int, parts: int) -> ReportDraft:
        return await self._parse(prompts.extract_messages(transcript, part, parts))

    async def merge(self, partials: list[ReportDraft]) -> ReportDraft:
        return await self._parse(prompts.merge_messages(partials))

    async def _parse(self, messages: list[dict]) -> ReportDraft:
        return await _parse(self._client, self.model, messages, ReportDraft, "the report")


async def _parse[T](
    client: openai.AsyncOpenAI, model: str, messages: list[dict], schema: type[T], what: str
) -> T:
    """Chat completion with Structured Outputs; every failure becomes a user-facing AIError."""
    try:
        completion = await client.chat.completions.parse(
            model=model, messages=messages, response_format=schema
        )
    except openai.LengthFinishReasonError as e:
        raise AIError(f"The AI response was cut off before {what} was complete.") from e
    except openai.ContentFilterFinishReasonError as e:
        raise AIError(f"OpenAI's content filter blocked {what} for this recording.") from e
    except openai.OpenAIError as e:
        raise _to_ai_error(e) from e
    message = completion.choices[0].message
    if message.refusal:
        raise AIError(f"The AI model declined to write {what}: {message.refusal}")
    if message.parsed is None:
        raise AIError(f"The AI model returned an empty answer for {what}.")
    return message.parsed


class OpenAIVideoAnalyzer:
    """Vision chat model: frames go out as base64 JPEG images, never as video."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        detail: str = "high",
        http_client: httpx2.AsyncClient | None = None,
        max_retries: int = 4,
    ):
        self.model = model
        self.name = f"openai/{model}"
        self.detail = detail
        self._client = _client(api_key, base_url, http_client, max_retries)

    async def analyze(
        self, frames: list[FrameRef], context: str, part: int, parts: int
    ) -> list[HighlightDraft]:
        content: list[dict] = [{"type": "text", "text": prompts.video_intro(context, part, parts)}]
        for f in frames:
            data = base64.b64encode(f.path.read_bytes()).decode("ascii")
            content.append({"type": "text", "text": f"Frame {f.index} at {f.time}"})
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{data}", "detail": self.detail},
                }
            )
        messages = [
            {"role": "system", "content": prompts.video_system(len(frames))},
            {"role": "user", "content": content},
        ]
        draft = await _parse(self._client, self.model, messages, VideoDraft, "the video analysis")
        return draft.highlights
