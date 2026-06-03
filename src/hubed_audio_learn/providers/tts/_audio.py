"""Shared audio helpers for TTS providers (timing recovery + MP3/WAV codecs)."""
from __future__ import annotations

import io
from typing import Sequence

import numpy as np
from pydub import AudioSegment

from hubed_audio_learn.schemas import Timing, TurnTiming

_DEFAULT_SAMPLE_RATE_HZ = 24000
_SILENCE_TOP_DB = 30  # librosa.effects.split threshold


def _recover_turn_timings(
    audio: np.ndarray,
    sample_rate: int,
    num_turns: int,
    fallback_char_counts: Sequence[int] | None = None,
) -> Timing:
    """Detect non-silent intervals via librosa; fall back to character-proportional.

    Returns a Timing with exactly `num_turns` entries.
    """
    import librosa  # heavy import — kept local

    intervals = librosa.effects.split(audio, top_db=_SILENCE_TOP_DB)
    if len(intervals) == num_turns:
        starts = [float(start) / sample_rate for start, _ in intervals]
        return Timing(turns=[TurnTiming(index=i, start_seconds=round(s, 3)) for i, s in enumerate(starts)])

    total_seconds = len(audio) / sample_rate
    if fallback_char_counts and sum(fallback_char_counts) > 0:
        cumulative = 0
        total_chars = sum(fallback_char_counts)
        starts = []
        for c in fallback_char_counts:
            starts.append(round(cumulative / total_chars * total_seconds, 3))
            cumulative += c
    else:
        per = total_seconds / max(num_turns, 1)
        starts = [round(i * per, 3) for i in range(num_turns)]
    return Timing(turns=[TurnTiming(index=i, start_seconds=s) for i, s in enumerate(starts)])


def _pcm_to_mp3(pcm_int16: bytes, sample_rate: int = _DEFAULT_SAMPLE_RATE_HZ) -> bytes:
    """Encode raw 16-bit mono PCM to MP3 via pydub/ffmpeg."""
    segment = AudioSegment(data=pcm_int16, sample_width=2, frame_rate=sample_rate, channels=1)
    buf = io.BytesIO()
    segment.export(buf, format="mp3", bitrate="96k")
    return buf.getvalue()


def decode_wav(wav_bytes: bytes) -> tuple[np.ndarray, int, bytes]:
    """Decode a WAV container to (float32 mono samples in [-1,1], sample_rate, int16 PCM bytes).

    The Spark /render endpoint returns a WAV container, not raw PCM. We need both
    the float array (for the silence-detection fallback) and the int16 PCM (for MP3 encode).
    """
    seg = AudioSegment.from_file(io.BytesIO(wav_bytes), format="wav").set_channels(1)
    if seg.sample_width != 2:
        seg = seg.set_sample_width(2)
    pcm_int16 = seg.raw_data
    samples = np.frombuffer(pcm_int16, dtype=np.int16).astype(np.float32) / 32768.0
    return samples, seg.frame_rate, pcm_int16
