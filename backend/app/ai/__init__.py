"""AI providers. Everything outside this package depends only on `interfaces`."""

import logging

from ..config import Settings
from .interfaces import AIError, Aligner, ReportGenerator, Transcriber, VideoAnalyzer

log = logging.getLogger(__name__)

SERVICE_NAMES = {"openai": "OpenAI", "openrouter": "OpenRouter"}


def _connection(settings: Settings) -> dict:
    """Key, endpoint and service of the cloud provider chosen in Settings (OpenAI or OpenRouter;
    both use the OpenAI adapter)."""
    if settings.cloud_provider not in SERVICE_NAMES:
        raise AIError(f"Unknown AI provider: {settings.cloud_provider}")
    if not settings.api_key:
        name = SERVICE_NAMES[settings.cloud_provider]
        raise AIError(f"No {name} API key is set. Add it in Settings, then click Retry.")
    openrouter = settings.cloud_provider == "openrouter"
    return {
        "api_key": settings.api_key,
        "base_url": settings.openrouter_base_url if openrouter else settings.openai_base_url,
        "openrouter": openrouter,
    }


def make_transcriber(settings: Settings) -> Transcriber:
    """Build the configured Transcriber. Raises AIError with a user-facing message if it can't."""
    if settings.provider == "fake":
        from .fake_impl import FakeTranscriber

        return FakeTranscriber()
    from .openai_impl import OpenAITranscriber

    return OpenAITranscriber(model=settings.transcription_model, **_connection(settings))


def make_report_generator(settings: Settings) -> ReportGenerator:
    """Build the configured ReportGenerator. Raises AIError with a user-facing message."""
    if settings.provider == "fake":
        from .fake_impl import FakeReportGenerator

        return FakeReportGenerator()
    from .openai_impl import OpenAIReportGenerator

    return OpenAIReportGenerator(model=settings.report_model, **_connection(settings))


def make_video_analyzer(settings: Settings) -> VideoAnalyzer:
    """Build the configured VideoAnalyzer. Raises AIError with a user-facing message."""
    if settings.provider == "fake":
        from .fake_impl import FakeVideoAnalyzer

        return FakeVideoAnalyzer()
    from .openai_impl import OpenAIVideoAnalyzer

    return OpenAIVideoAnalyzer(
        model=settings.video_model, detail=settings.video_detail, **_connection(settings)
    )


_aligners: dict[str, Aligner] = {}


def make_aligner(settings: Settings) -> Aligner | None:
    """The local aligner for text-only transcripts, or None if it is off or not installed.

    One per model directory for the whole process: its model is loaded once and reused.
    """
    if not settings.alignment_enabled:
        return None
    from . import whisperx_impl

    if not whisperx_impl.available():
        log.warning("whisperx is not installed: text-only transcripts get estimated times")
        return None
    key = str(settings.align_model_dir)
    if key not in _aligners:
        _aligners[key] = whisperx_impl.WhisperXAligner(settings.align_model_dir)
    return _aligners[key]
