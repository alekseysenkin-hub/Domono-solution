"""OpenAI adapter: the only module that imports the openai SDK."""

from pathlib import Path

import httpx2
import openai

from . import prompts
from .interfaces import AIError, ReportDraft, Segment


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
        self._client = _client(api_key, base_url, http_client, max_retries)

    async def transcribe(self, audio: Path) -> list[Segment]:
        try:
            resp = await self._client.audio.transcriptions.create(
                model=self.model,
                file=(audio.name, audio.read_bytes()),
                language="en",
                # verbose_json is what returns per-segment timestamps.
                response_format="verbose_json",
                timestamp_granularities=["segment"],
            )
        except openai.OpenAIError as e:
            raise _to_ai_error(e) from e
        return [
            Segment(start=s.start, end=s.end, text=s.text.strip())
            for s in resp.segments or []
            if s.text.strip()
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
        try:
            completion = await self._client.chat.completions.parse(
                model=self.model, messages=messages, response_format=ReportDraft
            )
        except openai.LengthFinishReasonError as e:
            raise AIError("The AI response was cut off before the report was complete.") from e
        except openai.ContentFilterFinishReasonError as e:
            raise AIError("OpenAI's content filter blocked the report for this recording.") from e
        except openai.OpenAIError as e:
            raise _to_ai_error(e) from e
        message = completion.choices[0].message
        if message.refusal:
            raise AIError(f"The AI model declined to write the report: {message.refusal}")
        if message.parsed is None:
            raise AIError("The AI model returned an empty report.")
        return message.parsed
