"""OpenAI adapter, also used for OpenRouter: the only module that imports the openai SDK."""

import base64
import json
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
from .openai_models import openrouter_model, timestamp_mode

OPENROUTER_URL = "https://openrouter.ai/api/v1"
# OpenRouter request option: route only to providers that don't store or train on prompts.
OPENROUTER_PROVIDER = {"data_collection": "deny"}


def _to_ai_error(e: openai.OpenAIError, service: str = "OpenAI") -> AIError:
    if isinstance(e, openai.AuthenticationError):
        return AIError(f"{service} rejected the API key. Check it in Settings, then click Retry.")
    if isinstance(e, openai.PermissionDeniedError):
        return AIError(f"{service} denied access: {e.message}")
    if isinstance(e, openai.RateLimitError):
        return AIError(f"{service} rate limit or quota exceeded: {e.message}")
    if isinstance(e, openai.APITimeoutError | openai.APIConnectionError):
        return AIError(
            f"Could not reach {service}. Check the internet connection, then click Retry."
        )
    if isinstance(e, openai.APIStatusError):
        if e.status_code == 402:
            return AIError(f"{service}: not enough credits on the account ({e.message})")
        return AIError(f"{service} error {e.status_code}: {e.message}")
    return AIError(f"{service} error: {e}")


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


class _Adapter:
    """Talks to OpenAI, or to OpenRouter's OpenAI-compatible API with the same models."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None,
        http_client: httpx2.AsyncClient | None,
        max_retries: int,
        openrouter: bool,
    ):
        self.openrouter = openrouter
        self.service = "OpenRouter" if openrouter else "OpenAI"
        self.model = openrouter_model(model) if openrouter else model
        self.name = f"openrouter/{self.model}" if openrouter else f"openai/{model}"
        if openrouter and base_url is None:
            base_url = OPENROUTER_URL
        self._client = _client(api_key, base_url, http_client, max_retries)

    async def _parse[T](self, messages: list[dict], schema: type[T], what: str) -> T:
        """Chat completion with Structured Outputs; every failure becomes a user-facing AIError."""
        extra = {"provider": OPENROUTER_PROVIDER} if self.openrouter else None
        try:
            completion = await self._client.chat.completions.parse(
                model=self.model, messages=messages, response_format=schema, extra_body=extra
            )
        except openai.LengthFinishReasonError as e:
            raise AIError(f"The AI response was cut off before {what} was complete.") from e
        except openai.ContentFilterFinishReasonError as e:
            raise AIError(f"The AI content filter blocked {what} for this recording.") from e
        except openai.OpenAIError as e:
            raise _to_ai_error(e, self.service) from e
        if not completion.choices:
            raise AIError(f"The AI model returned an empty answer for {what}.")
        message = completion.choices[0].message
        if message.refusal:
            raise AIError(f"The AI model declined to write {what}: {message.refusal}")
        if message.parsed is None:
            raise AIError(f"The AI model returned an empty answer for {what}.")
        return message.parsed


class OpenAITranscriber(_Adapter):
    """Speech to text. How times are obtained depends on the model (see openai_models)."""

    def __init__(
        self,
        api_key: str,
        model: str = "whisper-1",
        base_url: str | None = None,
        http_client: httpx2.AsyncClient | None = None,
        max_retries: int = 4,
        openrouter: bool = False,
    ):
        super().__init__(api_key, model, base_url, http_client, max_retries, openrouter)
        self.mode = timestamp_mode(model)
        self.timestamps = self.mode != "text"
        # OpenRouter stops waiting for the upstream provider after 60 s, so it gets shorter
        # chunks than the 10 min used with OpenAI.
        self.max_chunk_seconds = 300 if openrouter else None

    async def transcribe(self, audio: Path) -> list[Segment]:
        file = (audio.name, audio.read_bytes())
        try:
            if self.openrouter:
                segments = await self._openrouter(file)
            else:
                segments = await self._openai(file)
        except openai.OpenAIError as e:
            raise _to_ai_error(e, self.service) from e
        return [
            seg.model_copy(update={"text": seg.text.strip()})
            for seg in segments
            if seg.text.strip()
        ]

    async def _openai(self, file: tuple[str, bytes]) -> list[Segment]:
        transcriptions = self._client.audio.transcriptions
        if self.mode == "segments":
            resp = await transcriptions.create(
                model=self.model,
                file=file,
                language="en",
                # verbose_json is what returns per-segment timestamps.
                response_format="verbose_json",
                timestamp_granularities=["segment"],
            )
            return [Segment(start=s.start, end=s.end, text=s.text) for s in resp.segments or []]
        if self.mode == "diarized":
            resp = await transcriptions.create(
                model=self.model,
                file=file,
                language="en",
                response_format="diarized_json",
                chunking_strategy="auto",  # required for audio longer than 30 s
            )
            return [
                Segment(start=s.start, end=s.end, text=s.text, speaker=f"Speaker {s.speaker}")
                for s in resp.segments or []
            ]
        resp = await transcriptions.create(
            model=self.model, file=file, language="en", response_format="json"
        )
        return [Segment(start=0.0, end=0.0, text=resp.text)]

    async def _openrouter(self, file: tuple[str, bytes]) -> list[Segment]:
        """OpenRouter's /audio/transcriptions: OpenAI-style multipart, but segment times come
        only from verbose_json, and speakers from its own `diarize` flag (no diarized_json).
        Its own options go in multipart fields, nested objects as JSON strings."""
        extra: dict[str, str] = {"provider": json.dumps(OPENROUTER_PROVIDER)}
        if self.mode == "text":
            resp = await self._client.audio.transcriptions.create(
                model=self.model,
                file=file,
                language="en",
                response_format="json",
                extra_body=extra,
            )
            return [Segment(start=0.0, end=0.0, text=resp.text)]
        if self.mode == "diarized":
            extra["diarize"] = "true"
        resp = await self._client.audio.transcriptions.create(
            model=self.model,
            file=file,
            language="en",
            response_format="verbose_json",
            timestamp_granularities=["segment"],
            extra_body=extra,
        )
        return [
            Segment(start=s.start, end=s.end, text=s.text, speaker=_speaker(s))
            for s in resp.segments or []
        ]


def _speaker(segment) -> str | None:
    """OpenRouter's speaker label on a verbose_json segment: "A", or a number from 0."""
    speaker = getattr(segment, "speaker", None)
    if speaker is None or speaker == "":
        return None
    if isinstance(speaker, int) and 0 <= speaker < 26:
        speaker = chr(ord("A") + speaker)
    return f"Speaker {speaker}"


class OpenAIReportGenerator(_Adapter):
    """Chat model with Structured Outputs: the reply is validated against ReportDraft."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        http_client: httpx2.AsyncClient | None = None,
        max_retries: int = 4,
        openrouter: bool = False,
    ):
        super().__init__(api_key, model, base_url, http_client, max_retries, openrouter)

    async def extract(self, transcript: str, part: int, parts: int) -> ReportDraft:
        messages = prompts.extract_messages(transcript, part, parts)
        return await self._parse(messages, ReportDraft, "the report")

    async def merge(self, partials: list[ReportDraft]) -> ReportDraft:
        return await self._parse(prompts.merge_messages(partials), ReportDraft, "the report")


class OpenAIVideoAnalyzer(_Adapter):
    """Vision chat model: frames go out as base64 JPEG images, never as video."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        detail: str = "high",
        http_client: httpx2.AsyncClient | None = None,
        max_retries: int = 4,
        openrouter: bool = False,
    ):
        super().__init__(api_key, model, base_url, http_client, max_retries, openrouter)
        self.detail = detail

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
        draft = await self._parse(messages, VideoDraft, "the video analysis")
        return draft.highlights
