"""VibeVoice OSS TTS provider — HTTP client to the DGX Spark (stub; completed in Task 4)."""
from __future__ import annotations

from hubed_audio_learn.providers.tts.base import TTSProvider
from hubed_audio_learn.schemas import Script, Timing


class VibeVoiceTTSProvider(TTSProvider):
    name = "vibevoice"
    supported_languages = ["en"]

    def __init__(self, *, render_url: str, asr_url: str, timeout_seconds: int = 900):
        self.render_url = render_url.rstrip("/")
        self.asr_url = asr_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def render(self, script: Script) -> tuple[bytes, Timing]:
        raise NotImplementedError("VibeVoice render is implemented in Task 4.")
