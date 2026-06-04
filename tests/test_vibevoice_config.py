"""Config + dispatch tests for the VibeVoice provider."""
from __future__ import annotations

import pytest

from hubed_audio_learn.config import load_config
from hubed_audio_learn.providers.tts import load_tts_provider


def test_config_reads_vibevoice_env(monkeypatch):
    monkeypatch.setenv("VIBEVOICE_URL", "http://10.0.0.5:8100")
    monkeypatch.setenv("VIBEVOICE_ASR_URL", "http://10.0.0.5:8200")
    monkeypatch.setenv("VIBEVOICE_TIMEOUT_SECONDS", "1200")
    cfg = load_config(env_file=None)
    assert cfg.vibevoice_url == "http://10.0.0.5:8100"
    assert cfg.vibevoice_asr_url == "http://10.0.0.5:8200"
    assert cfg.vibevoice_timeout_seconds == 1200


def test_config_vibevoice_defaults(monkeypatch):
    monkeypatch.delenv("VIBEVOICE_URL", raising=False)
    monkeypatch.delenv("VIBEVOICE_ASR_URL", raising=False)
    monkeypatch.delenv("VIBEVOICE_TIMEOUT_SECONDS", raising=False)
    cfg = load_config(env_file=None)
    assert cfg.vibevoice_url == "http://localhost:8100"
    assert cfg.vibevoice_asr_url == "http://localhost:8200"
    assert cfg.vibevoice_timeout_seconds == 2400


def test_dispatch_constructs_vibevoice_provider():
    provider = load_tts_provider(
        "vibevoice",
        vibevoice_url="http://x:8100",
        vibevoice_asr_url="http://x:8200",
        vibevoice_timeout=900,
    )
    assert provider.name == "vibevoice"


def test_dispatch_unknown_provider_raises():
    with pytest.raises(ValueError, match="Unknown TTS provider"):
        load_tts_provider("nope")
