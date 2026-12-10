"""AI providers. Everything outside this package depends only on `interfaces`."""

from ..config import Settings
from .interfaces import AIError, ReportGenerator, Transcriber, VideoAnalyzer

NO_KEY = "No OpenAI API key is set. Add it in Settings, then click Retry."


def _openai_key(settings: Settings) -> str:
    if not settings.openai_api_key:
        raise AIError(NO_KEY)
    return settings.openai_api_key


def make_transcriber(settings: Settings) -> Transcriber:
    """Build the configured Transcriber. Raises AIError with a user-facing message if it can't."""
    if settings.ai_provider == "fake":
        from .fake_impl import FakeTranscriber

        return FakeTranscriber()
    if settings.ai_provider == "openai":
        from .openai_impl import OpenAITranscriber

        return OpenAITranscriber(
            api_key=_openai_key(settings),
            model=settings.transcription_model,
            base_url=settings.openai_base_url,
        )
    raise AIError(f"Unknown AI provider: {settings.ai_provider}")


def make_report_generator(settings: Settings) -> ReportGenerator:
    """Build the configured ReportGenerator. Raises AIError with a user-facing message."""
    if settings.ai_provider == "fake":
        from .fake_impl import FakeReportGenerator

        return FakeReportGenerator()
    if settings.ai_provider == "openai":
        from .openai_impl import OpenAIReportGenerator

        return OpenAIReportGenerator(
            api_key=_openai_key(settings),
            model=settings.report_model,
            base_url=settings.openai_base_url,
        )
    raise AIError(f"Unknown AI provider: {settings.ai_provider}")


def make_video_analyzer(settings: Settings) -> VideoAnalyzer:
    """Build the configured VideoAnalyzer. Raises AIError with a user-facing message."""
    if settings.ai_provider == "fake":
        from .fake_impl import FakeVideoAnalyzer

        return FakeVideoAnalyzer()
    if settings.ai_provider == "openai":
        from .openai_impl import OpenAIVideoAnalyzer

        return OpenAIVideoAnalyzer(
            api_key=_openai_key(settings),
            model=settings.video_model,
            base_url=settings.openai_base_url,
            detail=settings.video_detail,
        )
    raise AIError(f"Unknown AI provider: {settings.ai_provider}")
