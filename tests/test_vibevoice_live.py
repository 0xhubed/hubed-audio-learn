"""Live VibeVoice smoke test — requires the Spark services. Run manually:

    VIBEVOICE_URL=http://192.168.1.42:8100 VIBEVOICE_ASR_URL=http://192.168.1.42:8200 \
        pytest -m provider tests/test_vibevoice_live.py -v
"""
from __future__ import annotations

import os

import pytest

from hubed_audio_learn.providers.tts import load_tts_provider
from hubed_audio_learn.schemas import Host, Script, Turn

pytestmark = pytest.mark.provider


def _script() -> Script:
    return Script(
        outline_ref="outline.json",
        host_a=Host(name="Alex", voice_id="vibevoice:alex", persona="curious"),
        host_b=Host(name="Sam", voice_id="vibevoice:sam", persona="explainer"),
        turns=[
            Turn(speaker="A", text="Welcome to the show about Kalman filters.", section_ref="intro"),
            Turn(speaker="B", text="Today we explain how they fuse noisy measurements.", section_ref="intro"),
            Turn(speaker="A", text="Let us start with the prediction step.", section_ref="body"),
        ],
    )


def test_live_vibevoice_render_and_timing():
    provider = load_tts_provider(
        "vibevoice",
        vibevoice_url=os.environ.get("VIBEVOICE_URL", "http://localhost:8100"),
        vibevoice_asr_url=os.environ.get("VIBEVOICE_ASR_URL", "http://localhost:8200"),
        vibevoice_timeout=900,
    )
    mp3, timing = provider.render(_script())
    assert mp3[:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3")  # MP3 magic
    assert len(mp3) > 1000
    assert len(timing.turns) == 3
    starts = [t.start_seconds for t in timing.turns]
    assert starts == sorted(starts)
    assert starts[0] == 0.0
