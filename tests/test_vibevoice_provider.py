"""VibeVoice provider tests with HTTP fully mocked (no Spark required)."""
from __future__ import annotations

import io
import json
from unittest.mock import patch

import numpy as np
from pydub import AudioSegment

from hubed_audio_learn.providers.tts.vibevoice import VibeVoiceTTSProvider
from hubed_audio_learn.schemas import Host, Script, Turn


def _make_script(num_turns: int = 4) -> Script:
    return Script(
        outline_ref="outline.json",
        host_a=Host(name="Alex", voice_id="vibevoice:alex", persona="curious"),
        host_b=Host(name="Sam", voice_id="vibevoice:sam", persona="explainer"),
        turns=[
            Turn(speaker="A" if i % 2 == 0 else "B", text=f"Turn number {i} here.", section_ref="intro")
            for i in range(num_turns)
        ],
    )


def _fake_wav(seconds: float = 4.0, sr: int = 24000) -> bytes:
    pcm = np.zeros(int(sr * seconds), dtype=np.int16).tobytes()
    seg = AudioSegment(data=pcm, sample_width=2, frame_rate=sr, channels=1)
    buf = io.BytesIO()
    seg.export(buf, format="wav")
    return buf.getvalue()


def _provider() -> VibeVoiceTTSProvider:
    return VibeVoiceTTSProvider(
        render_url="http://spark:8100",
        asr_url="http://spark:8200",
        timeout_seconds=10,
    )


def test_render_builds_request_uses_asr_timing():
    provider = _provider()
    script = _make_script(4)
    wav = _fake_wav()
    asr_payload = {
        "segments": [
            {"start_time": 0.0, "end_time": 1.0, "speaker_id": 0, "text": "Turn number 0 here."},
            {"start_time": 1.0, "end_time": 2.0, "speaker_id": 1, "text": "Turn number 1 here."},
            {"start_time": 2.0, "end_time": 3.0, "speaker_id": 0, "text": "Turn number 2 here."},
            {"start_time": 3.0, "end_time": 4.0, "speaker_id": 1, "text": "Turn number 3 here."},
        ],
        "raw_text": "...",
    }

    captured = {}

    def fake_post_json(url, payload, timeout):
        captured["render_url"] = url
        captured["payload"] = payload
        return wav

    def fake_post_multipart(url, field_name, filename, data, timeout):
        captured["asr_url"] = url
        return json.dumps(asr_payload).encode("utf-8")

    with patch.object(provider, "_post_json", side_effect=fake_post_json), \
         patch.object(provider, "_post_multipart", side_effect=fake_post_multipart):
        mp3, timing = provider.render(script)

    assert captured["render_url"] == "http://spark:8100/render"
    assert captured["asr_url"] == "http://spark:8200/transcribe"
    speakers = [t["speaker"] for t in captured["payload"]["turns"]]
    assert speakers == ["alex", "sam", "alex", "sam"]
    assert captured["payload"]["turns"][0]["text"] == "Turn number 0 here."
    assert isinstance(mp3, bytes) and len(mp3) > 0
    assert len(timing.turns) == 4
    starts = [t.start_seconds for t in timing.turns]
    assert starts[0] == 0.0
    assert starts == sorted(starts)
    assert starts[-1] > 0.0


def test_render_falls_back_when_asr_unavailable():
    provider = _provider()
    script = _make_script(3)
    wav = _fake_wav()

    with patch.object(provider, "_post_json", return_value=wav), \
         patch.object(provider, "_post_multipart", side_effect=ConnectionError("asr down")):
        mp3, timing = provider.render(script)

    assert isinstance(mp3, bytes) and len(mp3) > 0
    assert len(timing.turns) == 3


def test_render_falls_back_on_low_confidence():
    provider = _provider()
    script = _make_script(3)
    wav = _fake_wav()
    garbage = {"segments": [{"start_time": 0.0, "end_time": 4.0, "speaker_id": 0,
                             "text": "totally different transcript"}], "raw_text": "x"}

    with patch.object(provider, "_post_json", return_value=wav), \
         patch.object(provider, "_post_multipart", return_value=json.dumps(garbage).encode()):
        mp3, timing = provider.render(script)

    assert len(timing.turns) == 3


def test_render_raises_when_tts_unreachable():
    provider = _provider()
    script = _make_script(2)
    with patch.object(provider, "_post_json", side_effect=ConnectionError("refused")):
        try:
            provider.render(script)
            assert False, "expected RuntimeError"
        except RuntimeError as exc:
            assert "8100" in str(exc) or "render" in str(exc)


def test_render_raises_with_http_error_body():
    import urllib.error

    provider = _provider()
    script = _make_script(2)
    err = urllib.error.HTTPError(
        "http://spark:8100/render", 400, "Bad Request", {},
        io.BytesIO(b'{"detail":"voice not found"}'),
    )
    with patch.object(provider, "_post_json", side_effect=err):
        try:
            provider.render(script)
            assert False, "expected RuntimeError"
        except RuntimeError as exc:
            assert "400" in str(exc)
            assert "voice not found" in str(exc)
