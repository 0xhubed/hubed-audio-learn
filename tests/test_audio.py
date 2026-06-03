"""Unit tests for shared TTS audio helpers."""
from __future__ import annotations

import io

import numpy as np
from pydub import AudioSegment

from hubed_audio_learn.providers.tts._audio import (
    _pcm_to_mp3,
    _recover_turn_timings,
    decode_wav,
)


def test_recover_turn_timings_uses_silence_splits_when_count_matches():
    sr = 24000
    total = np.zeros(sr * 6, dtype=np.float32)
    total[0:sr] = 0.5
    total[sr * 2:sr * 3] = 0.5
    total[sr * 4:sr * 5] = 0.5
    timings = _recover_turn_timings(total, sr, num_turns=3)
    starts = [t.start_seconds for t in timings.turns]
    assert starts[0] == 0.0
    assert 1.5 < starts[1] < 2.5
    assert 3.5 < starts[2] < 4.5


def test_recover_turn_timings_falls_back_to_char_proportional():
    sr = 24000
    flat = np.full(sr * 6, 0.5, dtype=np.float32)
    timings = _recover_turn_timings(flat, sr, num_turns=3, fallback_char_counts=[10, 20, 30])
    starts = [t.start_seconds for t in timings.turns]
    assert starts == sorted(starts)
    assert starts[0] == 0.0
    assert starts[-1] < 6.0


def test_pcm_to_mp3_produces_nonempty_mp3():
    sr = 24000
    pcm = np.zeros(sr, dtype=np.int16).tobytes()
    mp3 = _pcm_to_mp3(pcm, sample_rate=sr)
    assert isinstance(mp3, bytes)
    assert len(mp3) > 0


def test_decode_wav_round_trips_samples_and_rate():
    sr = 24000
    pcm = (np.ones(sr, dtype=np.int16) * 1000).tobytes()
    seg = AudioSegment(data=pcm, sample_width=2, frame_rate=sr, channels=1)
    buf = io.BytesIO()
    seg.export(buf, format="wav")

    samples, rate, pcm_int16 = decode_wav(buf.getvalue())
    assert rate == sr
    assert samples.dtype == np.float32
    assert len(samples) == sr
    assert isinstance(pcm_int16, bytes)
    assert len(pcm_int16) == sr * 2


def test_decode_wav_normalises_32bit_to_16bit():
    """decode_wav must convert non-16-bit WAV to 16-bit before returning."""
    sr = 24000
    # Build 32-bit int PCM (sample_width=4)
    pcm32 = np.zeros(sr, dtype=np.int32).tobytes()
    seg = AudioSegment(data=pcm32, sample_width=4, frame_rate=sr, channels=1)
    buf = io.BytesIO()
    seg.export(buf, format="wav")

    samples, rate, pcm_int16 = decode_wav(buf.getvalue())
    assert rate == sr
    # Output must be exactly 2 bytes per sample regardless of source width
    assert len(pcm_int16) == sr * 2
    assert samples.dtype == np.float32
    assert len(samples) == sr
