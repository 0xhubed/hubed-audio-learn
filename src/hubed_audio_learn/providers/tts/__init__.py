"""TTS provider implementations."""
from hubed_audio_learn.providers.tts.base import TTSProvider

__all__ = ["TTSProvider", "load_tts_provider"]


def load_tts_provider(
    name: str,
    *,
    api_key: str = "",
    model: str = "",
    vibevoice_url: str = "http://localhost:8100",
    vibevoice_asr_url: str = "http://localhost:8200",
    vibevoice_timeout: int = 2400,
) -> TTSProvider:
    if name == "gemini":
        from hubed_audio_learn.providers.tts.gemini import GeminiTTSProvider
        return GeminiTTSProvider(api_key=api_key, model=model)
    if name == "vibevoice":
        from hubed_audio_learn.providers.tts.vibevoice import VibeVoiceTTSProvider
        return VibeVoiceTTSProvider(
            render_url=vibevoice_url,
            asr_url=vibevoice_asr_url,
            timeout_seconds=vibevoice_timeout,
        )
    raise ValueError(f"Unknown TTS provider: {name!r}. Supported: 'gemini', 'vibevoice'.")
