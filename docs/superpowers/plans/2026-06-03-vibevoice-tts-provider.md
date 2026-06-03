# VibeVoice TTS Provider Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an OSS `vibevoice` TTS provider that renders a script on the DGX Spark over HTTP, measures per-turn slide-sync timing via the Spark's ASR service, and exposes an `audio-learn retts` subcommand for an apples-to-apples A/B against the Gemini baseline.

**Architecture:** The repo runs on an Ubuntu server and is a pure **HTTP client** to two services already running on the Spark: `POST :8100/render` (JSON → `audio/wav`) and `POST :8200/transcribe` (multipart WAV → timestamped segments). New code: a shared `_audio.py` (refactored out of `gemini.py`, plus a WAV decoder), an `_align.py` that maps ASR segments to script turns, a `vibevoice.py` provider, config wiring, and the `retts` CLI. The reference servers already exist on the Spark and are **documented, not vendored**.

**Tech Stack:** Python 3, pydantic schemas, stdlib `urllib` for HTTP (no new dependency), pydub/ffmpeg for MP3, numpy + librosa for fallback timing, pytest with mocked HTTP.

**Canonical spec:** [docs/superpowers/specs/2026-06-02-vibevoice-tts-provider-design.md](../specs/2026-06-02-vibevoice-tts-provider-design.md) (reconciled 2026-06-03 to the as-built Spark API).

---

## As-built Spark contract (source of truth for this plan)

- **TTS** `POST http://<spark>:8100/render`, JSON body:
  ```json
  {"turns": [{"speaker": "alex", "text": "..."}, {"speaker": "sam", "text": "..."}],
   "cfg_scale": 1.3, "ddpm_steps": 10, "seed": null}
  ```
  The `speaker` value **is** the voice clip name (resolved to `voices/<name>.wav`). Response: `audio/wav` (24 kHz mono).
- **ASR** `POST http://<spark>:8200/transcribe`, multipart `audio=@episode.wav`. Response:
  ```json
  {"segments": [{"start_time": 0, "end_time": 6.67, "speaker_id": 0, "text": "..."}],
   "raw_text": "..."}
  ```
- Spark reachable at `192.168.1.42` (LAN) or `100.104.221.46` (Tailscale).

## File structure

| File | Responsibility | Action |
|---|---|---|
| `src/hubed_audio_learn/providers/tts/_audio.py` | Shared timing + MP3/WAV helpers (DRY) | Create |
| `src/hubed_audio_learn/providers/tts/gemini.py` | Import helpers from `_audio` (no behavior change) | Modify |
| `src/hubed_audio_learn/providers/tts/_align.py` | Map ASR segments → per-turn `Timing` + confidence | Create |
| `src/hubed_audio_learn/providers/tts/vibevoice.py` | HTTP client provider: render → transcribe → align → encode | Create |
| `src/hubed_audio_learn/providers/tts/__init__.py` | Dispatch `vibevoice` in `load_tts_provider` | Modify |
| `src/hubed_audio_learn/config.py` | Add `vibevoice_url` / `vibevoice_asr_url` / `vibevoice_timeout_seconds` | Modify |
| `src/hubed_audio_learn/cli.py` | Add `retts` subcommand; pass new config to dispatch | Modify |
| `.env.example` | Document VibeVoice env vars | Modify |
| `docs/spark-vibevoice-setup.md` | Update to the as-built `/render` + `/transcribe` contract | Modify |
| `tests/test_audio.py` | Tests for the refactored helpers + WAV decode | Create |
| `tests/test_align.py` | Alignment unit tests (hand-written fixtures) | Create |
| `tests/test_vibevoice_provider.py` | Provider tests with mocked HTTP | Create |
| `tests/test_retts.py` | `retts` CLI test with a fake provider | Create |

---

## Task 1: Extract shared audio helpers into `_audio.py`

Behavior-preserving refactor (DRY): move `_recover_turn_timings` and `_pcm_to_mp3` out of `gemini.py`, add `decode_wav` for the VibeVoice WAV response. `gemini.py` re-imports them so existing tests and behavior are untouched.

**Files:**
- Create: `src/hubed_audio_learn/providers/tts/_audio.py`
- Create: `tests/test_audio.py`
- Modify: `src/hubed_audio_learn/providers/tts/gemini.py`

- [ ] **Step 1: Write the failing test** — `tests/test_audio.py`

```python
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
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pytest tests/test_audio.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'hubed_audio_learn.providers.tts._audio'`

- [ ] **Step 3: Create `_audio.py`** — move the two functions verbatim and add `decode_wav`

```python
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
    pcm_int16 = seg.raw_data
    samples = np.frombuffer(pcm_int16, dtype=np.int16).astype(np.float32) / 32768.0
    return samples, seg.frame_rate, pcm_int16
```

- [ ] **Step 4: Update `gemini.py` to import from `_audio`**

Replace the local definitions of `_recover_turn_timings` and `_pcm_to_mp3` (lines ~34–75) and the `io`/`Sequence`/`AudioSegment` imports they needed. Keep `_format_dialogue_prompt` and the class. The top of the file becomes:

```python
"""Gemini multi-speaker TTS provider.

Gemini's TTS API returns a single raw PCM stream for the whole dialogue.
We recover per-turn start offsets via silence detection on the waveform.
When silence detection does not yield a clean split, we fall back to
character-proportional timing — coarse but safe.
"""
from __future__ import annotations

import numpy as np
from google import genai
from google.genai import types as genai_types

from hubed_audio_learn.providers.tts._audio import _pcm_to_mp3, _recover_turn_timings
from hubed_audio_learn.providers.tts.base import TTSProvider
from hubed_audio_learn.schemas import Script, Timing

_SAMPLE_RATE_HZ = 24000  # Gemini TTS PCM output
```

Delete the old `_SILENCE_TOP_DB` constant and the two moved functions from `gemini.py`. Leave the rest (`_format_dialogue_prompt`, `GeminiTTSProvider`) unchanged. `TurnTiming` is no longer imported in `gemini.py` — remove it from the schemas import if present.

> Note: `tests/test_gemini_provider.py` imports `_recover_turn_timings` from `hubed_audio_learn.providers.tts.gemini`. The re-import above keeps that name resolvable, so that test stays green without edits.

- [ ] **Step 5: Run the test to verify it passes**

Run: `pytest tests/test_audio.py tests/test_gemini_provider.py -v`
Expected: PASS (all tests, including the existing Gemini ones)

- [ ] **Step 6: Run the full suite to prove the refactor is behavior-preserving**

Run: `pytest -q`
Expected: all previously-passing tests still pass (42+ passed)

- [ ] **Step 7: Commit**

```bash
git add src/hubed_audio_learn/providers/tts/_audio.py src/hubed_audio_learn/providers/tts/gemini.py tests/test_audio.py
git commit -m "refactor: extract shared TTS audio helpers into _audio.py + add decode_wav"
```

---

## Task 2: ASR-to-turns alignment in `_align.py`

`align_segments_to_turns(segments, turns)` returns `(Timing, confidence)`. It builds a character timeline from the ASR segments (each segment's char span maps linearly to its `[start, end]` time window), then locates each turn's known text in that timeline and interpolates a start time. Interpolation by character position means it produces distinct increasing offsets **even when one ASR segment covers several turns** — the coarse-segmentation risk flagged by the Spark builder. When a turn's text cannot be found, confidence drops; the provider falls back to silence/char timing on low confidence.

**Files:**
- Create: `src/hubed_audio_learn/providers/tts/_align.py`
- Create: `tests/test_align.py`

- [ ] **Step 1: Write the failing tests** — `tests/test_align.py`

```python
"""Unit tests for ASR-segment → script-turn alignment."""
from __future__ import annotations

from hubed_audio_learn.providers.tts._align import align_segments_to_turns
from hubed_audio_learn.schemas import Host, Script, Turn


def _turns(*texts: str) -> list[Turn]:
    return [
        Turn(speaker="A" if i % 2 == 0 else "B", text=t, section_ref="intro")
        for i, t in enumerate(texts)
    ]


def test_clean_one_to_one_alignment():
    segments = [
        {"start_time": 0.0, "end_time": 2.0, "text": "Hello there"},
        {"start_time": 2.0, "end_time": 4.0, "text": "How are you"},
        {"start_time": 4.0, "end_time": 6.0, "text": "I am fine"},
    ]
    turns = _turns("Hello there", "How are you", "I am fine")
    timing, confidence = align_segments_to_turns(segments, turns)
    starts = [t.start_seconds for t in timing.turns]
    assert confidence == 1.0
    assert starts[0] == 0.0
    assert 1.9 < starts[1] < 2.1
    assert 3.9 < starts[2] < 4.1


def test_asr_splits_one_turn_into_two_segments():
    segments = [
        {"start_time": 0.0, "end_time": 1.0, "text": "Hello"},
        {"start_time": 1.0, "end_time": 2.0, "text": "there friend"},
    ]
    turns = _turns("Hello there friend")
    timing, confidence = align_segments_to_turns(segments, turns)
    assert confidence == 1.0
    assert timing.turns[0].start_seconds == 0.0


def test_asr_merges_many_turns_into_one_segment():
    # One coarse segment spanning two turns -> interpolate by char position.
    segments = [{"start_time": 0.0, "end_time": 4.0, "text": "alpha beta gamma delta"}]
    turns = _turns("alpha beta", "gamma delta")
    timing, confidence = align_segments_to_turns(segments, turns)
    starts = [t.start_seconds for t in timing.turns]
    assert confidence == 1.0
    assert starts[0] == 0.0
    assert starts[1] > starts[0]          # distinct, increasing
    assert 1.5 < starts[1] < 3.0          # roughly mid-segment


def test_divergent_text_yields_low_confidence():
    segments = [{"start_time": 0.0, "end_time": 4.0, "text": "completely unrelated words here"}]
    turns = _turns("Hello there", "How are you")
    timing, confidence = align_segments_to_turns(segments, turns)
    assert confidence < 0.5
    assert len(timing.turns) == 2          # still returns one entry per turn


def test_empty_segments_yields_zero_confidence():
    turns = _turns("Hello there")
    timing, confidence = align_segments_to_turns([], turns)
    assert confidence == 0.0
    assert len(timing.turns) == 1
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_align.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'hubed_audio_learn.providers.tts._align'`

- [ ] **Step 3: Create `_align.py`**

```python
"""Align ASR segments to known script turns to recover per-turn start offsets.

The ASR returns ordered, timestamped segments; the script turns are ground-truth
text in the same order. We build a character timeline (each segment's char span
maps linearly to its [start, end] time window), locate each turn's text in that
timeline, and interpolate a start time from the character offset. Interpolation by
char position yields distinct, increasing offsets even when one ASR segment spans
several turns (coarse diarization). Turns whose text cannot be located lower the
confidence; the caller falls back to silence/char timing when confidence is low.
"""
from __future__ import annotations

import re

from hubed_audio_learn.schemas import Script, Timing, TurnTiming

_MATCH_PREFIX_CHARS = 40  # match on a leading slice to tolerate ASR tail drift


def _norm(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def align_segments_to_turns(segments: list[dict], turns: list) -> tuple[Timing, float]:
    """Return (Timing with one start per turn, confidence in [0, 1])."""
    # Build the normalized char timeline and per-segment char spans.
    spans: list[tuple[int, int, float, float]] = []  # (start_char, end_char, t_start, t_end)
    full_text = ""
    cursor_char = 0
    for seg in segments:
        norm = _norm(str(seg.get("text", "")))
        if not norm:
            continue
        if full_text:
            full_text += " "
            cursor_char += 1
        start_char = cursor_char
        full_text += norm
        cursor_char += len(norm)
        spans.append((start_char, cursor_char, float(seg["start_time"]), float(seg["end_time"])))

    def char_to_time(idx: int) -> float:
        for sc, ec, ts, te in spans:
            if idx < ec:
                if ec == sc:
                    return ts
                frac = min(max((idx - sc) / (ec - sc), 0.0), 1.0)
                return ts + frac * (te - ts)
        return spans[-1][3] if spans else 0.0

    search_cursor = 0
    matched = 0
    starts: list[float] = []
    for turn in turns:
        needle = _norm(turn.text)
        probe = needle[:_MATCH_PREFIX_CHARS]
        pos = full_text.find(probe, search_cursor) if probe else -1
        if pos == -1:
            starts.append(round(char_to_time(search_cursor), 3))
        else:
            starts.append(round(char_to_time(pos), 3))
            search_cursor = pos + len(needle)
            matched += 1

    # Enforce monotonic non-decreasing starts.
    for i in range(1, len(starts)):
        if starts[i] < starts[i - 1]:
            starts[i] = starts[i - 1]

    confidence = (matched / len(turns)) if turns else 0.0
    timing = Timing(turns=[TurnTiming(index=i, start_seconds=s) for i, s in enumerate(starts)])
    return timing, confidence
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_align.py -v`
Expected: PASS (5 tests)

- [ ] **Step 5: Commit**

```bash
git add src/hubed_audio_learn/providers/tts/_align.py tests/test_align.py
git commit -m "feat: ASR-segment to script-turn alignment with confidence signal"
```

---

## Task 3: Config fields + provider dispatch + `.env.example`

Add the three VibeVoice config fields, wire them through `load_tts_provider`, and document them. `load_tts_provider`'s new params are optional so the existing `podcast` call is unaffected.

**Files:**
- Modify: `src/hubed_audio_learn/config.py`
- Modify: `src/hubed_audio_learn/providers/tts/__init__.py`
- Modify: `.env.example`
- Create: `tests/test_vibevoice_config.py`

- [ ] **Step 1: Write the failing test** — `tests/test_vibevoice_config.py`

```python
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
    cfg = load_config(env_file=None)
    assert cfg.vibevoice_url == "http://localhost:8100"
    assert cfg.vibevoice_asr_url == "http://localhost:8200"
    assert cfg.vibevoice_timeout_seconds == 900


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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_vibevoice_config.py -v`
Expected: FAIL (`Config` has no `vibevoice_url`; dispatch has no `vibevoice` case)

- [ ] **Step 3: Add the config fields** — `config.py`

Add to the `Config` model (after `gemini_tts_model`):

```python
    vibevoice_url: str = "http://localhost:8100"
    vibevoice_asr_url: str = "http://localhost:8200"
    vibevoice_timeout_seconds: int = 900
```

Add to the `load_config` `Config(...)` constructor call:

```python
        vibevoice_url=os.environ.get("VIBEVOICE_URL", "http://localhost:8100"),
        vibevoice_asr_url=os.environ.get("VIBEVOICE_ASR_URL", "http://localhost:8200"),
        vibevoice_timeout_seconds=int(os.environ.get("VIBEVOICE_TIMEOUT_SECONDS", "900")),
```

- [ ] **Step 4: Update the dispatcher** — `providers/tts/__init__.py`

```python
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
    vibevoice_timeout: int = 900,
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
```

> `VibeVoiceTTSProvider` does not exist yet (Task 4). `test_dispatch_constructs_vibevoice_provider` will fail on import until Task 4 lands — that is expected. To keep Task 3 self-contained and green, temporarily place a minimal stub class in `vibevoice.py` now and flesh it out in Task 4:
>
> ```python
> # src/hubed_audio_learn/providers/tts/vibevoice.py  (stub — completed in Task 4)
> from __future__ import annotations
> from hubed_audio_learn.providers.tts.base import TTSProvider
> from hubed_audio_learn.schemas import Script, Timing
>
> class VibeVoiceTTSProvider(TTSProvider):
>     name = "vibevoice"
>     supported_languages = ["en"]
>     def __init__(self, *, render_url: str, asr_url: str, timeout_seconds: int = 900):
>         self.render_url = render_url.rstrip("/")
>         self.asr_url = asr_url.rstrip("/")
>         self.timeout_seconds = timeout_seconds
>     def render(self, script: Script) -> tuple[bytes, Timing]:
>         raise NotImplementedError
> ```

- [ ] **Step 5: Update `.env.example`** — add after the existing `HOST_B_VOICE` line

```bash
# --- VibeVoice OSS TTS (set TTS_PROVIDER=vibevoice to use; runs on the DGX Spark) ---
# The repo runs on a separate host, so point these at the Spark, not localhost.
# LAN example: http://192.168.1.42:8100  /  Tailscale: http://100.104.221.46:8100
VIBEVOICE_URL=http://localhost:8100
VIBEVOICE_ASR_URL=http://localhost:8200
VIBEVOICE_TIMEOUT_SECONDS=900
# When TTS_PROVIDER=vibevoice, HOST_A_VOICE/HOST_B_VOICE are clip names on the Spark
# (e.g. alex / sam), not Gemini voice names.
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `pytest tests/test_vibevoice_config.py -v`
Expected: PASS (4 tests)

- [ ] **Step 7: Commit**

```bash
git add src/hubed_audio_learn/config.py src/hubed_audio_learn/providers/tts/__init__.py src/hubed_audio_learn/providers/tts/vibevoice.py .env.example tests/test_vibevoice_config.py
git commit -m "feat: VibeVoice config fields + provider dispatch wiring"
```

---

## Task 4: VibeVoice provider (`vibevoice.py`)

The provider builds the `/render` request (host A turns → host A's voice name as `speaker`, host B → host B's voice name), POSTs JSON, receives WAV, POSTs that WAV to `/transcribe` as multipart, maps segments to the internal shape, aligns, and encodes MP3. On any ASR/alignment failure or low confidence it falls back to silence/char timing. HTTP uses stdlib `urllib` (no new dependency); a small multipart encoder builds the `/transcribe` body.

**Files:**
- Modify: `src/hubed_audio_learn/providers/tts/vibevoice.py` (replace the Task-3 stub)
- Create: `tests/test_vibevoice_provider.py`

- [ ] **Step 1: Write the failing tests** — `tests/test_vibevoice_provider.py`

```python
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
    # Speaker field carries the resolved voice clip name, not "A"/"B".
    speakers = [t["speaker"] for t in captured["payload"]["turns"]]
    assert speakers == ["alex", "sam", "alex", "sam"]
    assert captured["payload"]["turns"][0]["text"] == "Turn number 0 here."
    assert isinstance(mp3, bytes) and len(mp3) > 0
    assert len(timing.turns) == 4
    # ASR timing used: distinct increasing offsets matching the segments.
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
    assert len(timing.turns) == 3  # fallback still produces one entry per turn


def test_render_falls_back_on_low_confidence():
    provider = _provider()
    script = _make_script(3)
    wav = _fake_wav()
    garbage = {"segments": [{"start_time": 0.0, "end_time": 4.0, "speaker_id": 0,
                             "text": "totally different transcript"}], "raw_text": "x"}

    with patch.object(provider, "_post_json", return_value=wav), \
         patch.object(provider, "_post_multipart", return_value=json.dumps(garbage).encode()):
        mp3, timing = provider.render(script)

    assert len(timing.turns) == 3  # alignment confidence low -> fallback path


def test_render_raises_when_tts_unreachable():
    provider = _provider()
    script = _make_script(2)
    with patch.object(provider, "_post_json", side_effect=ConnectionError("refused")):
        try:
            provider.render(script)
            assert False, "expected RuntimeError"
        except RuntimeError as exc:
            assert "8100" in str(exc) or "render" in str(exc)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_vibevoice_provider.py -v`
Expected: FAIL (`render` raises `NotImplementedError` / `_post_json` missing)

- [ ] **Step 3: Implement the provider** — replace `vibevoice.py`

```python
"""VibeVoice OSS TTS provider — HTTP client to the DGX Spark.

Renders the whole dialogue on the Spark (POST /render -> WAV), then measures
per-turn timing by transcribing that audio on the Spark (POST /transcribe ->
timestamped segments) and aligning the segments back to the known script turns.
Falls back to silence/character-proportional timing when ASR is unavailable or
alignment confidence is low. HTTP uses stdlib urllib (no extra dependency).
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request

from hubed_audio_learn.providers.tts._align import align_segments_to_turns
from hubed_audio_learn.providers.tts._audio import _pcm_to_mp3, _recover_turn_timings, decode_wav
from hubed_audio_learn.providers.tts.base import TTSProvider
from hubed_audio_learn.schemas import Script, Timing

logger = logging.getLogger(__name__)

_CONFIDENCE_THRESHOLD = 0.5
_DEFAULT_CFG_SCALE = 1.3
_DEFAULT_DDPM_STEPS = 10
_MULTIPART_BOUNDARY = "----hubedaudiolearnboundary"


class VibeVoiceTTSProvider(TTSProvider):
    name = "vibevoice"
    supported_languages = ["en"]

    def __init__(self, *, render_url: str, asr_url: str, timeout_seconds: int = 900):
        self.render_url = render_url.rstrip("/")
        self.asr_url = asr_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    # --- HTTP helpers (patched in unit tests) ---------------------------------
    def _post_json(self, url: str, payload: dict, timeout: int) -> bytes:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()

    def _post_multipart(self, url: str, field_name: str, filename: str, data: bytes, timeout: int) -> bytes:
        b = _MULTIPART_BOUNDARY
        head = (
            f"--{b}\r\n"
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: audio/wav\r\n\r\n"
        ).encode("utf-8")
        tail = f"\r\n--{b}--\r\n".encode("utf-8")
        body = head + data + tail
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={b}"}, method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()

    # --- main ------------------------------------------------------------------
    def render(self, script: Script) -> tuple[bytes, Timing]:
        payload = self._build_render_payload(script)
        render_url = f"{self.render_url}/render"
        try:
            wav_bytes = self._post_json(render_url, payload, self.timeout_seconds)
        except (urllib.error.URLError, ConnectionError, OSError) as exc:
            raise RuntimeError(f"VibeVoice render failed at {render_url}: {exc}") from exc
        if not wav_bytes:
            raise RuntimeError(f"VibeVoice render returned empty audio from {render_url}")

        samples, sample_rate, pcm_int16 = decode_wav(wav_bytes)
        mp3 = _pcm_to_mp3(pcm_int16, sample_rate=sample_rate)
        timing = self._timing_for(script, wav_bytes, samples, sample_rate)
        return mp3, timing

    def _build_render_payload(self, script: Script) -> dict:
        voice_a = script.host_a.voice_id.split(":")[-1]
        voice_b = script.host_b.voice_id.split(":")[-1]
        turns = [
            {"speaker": voice_a if t.speaker == "A" else voice_b, "text": t.text}
            for t in script.turns
        ]
        return {
            "turns": turns,
            "cfg_scale": _DEFAULT_CFG_SCALE,
            "ddpm_steps": _DEFAULT_DDPM_STEPS,
            "seed": None,
        }

    def _timing_for(self, script: Script, wav_bytes: bytes, samples, sample_rate: int) -> Timing:
        asr_url = f"{self.asr_url}/transcribe"
        try:
            raw = self._post_multipart(asr_url, "audio", "episode.wav", wav_bytes, self.timeout_seconds)
            segments = json.loads(raw).get("segments", [])
            timing, confidence = align_segments_to_turns(segments, script.turns)
            if confidence >= _CONFIDENCE_THRESHOLD:
                return timing
            logger.warning(
                "VibeVoice ASR alignment confidence %.2f < %.2f; using fallback timing.",
                confidence, _CONFIDENCE_THRESHOLD,
            )
        except (urllib.error.URLError, ConnectionError, OSError, ValueError, KeyError) as exc:
            logger.warning("VibeVoice ASR timing unavailable (%s); using fallback timing.", exc)

        char_counts = [len(t.text) for t in script.turns]
        return _recover_turn_timings(
            samples, sample_rate=sample_rate, num_turns=len(script.turns),
            fallback_char_counts=char_counts,
        )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_vibevoice_provider.py tests/test_vibevoice_config.py -v`
Expected: PASS (8 tests total)

- [ ] **Step 5: Commit**

```bash
git add src/hubed_audio_learn/providers/tts/vibevoice.py tests/test_vibevoice_provider.py
git commit -m "feat: VibeVoice TTS provider (render + ASR-measured timing + fallback)"
```

---

## Task 5: `retts` CLI subcommand

`audio-learn retts <script.json> --tts <provider> [--out DIR] [--topic STR]` re-renders an existing episode through a chosen TTS engine, running only **tts → html_render → package**. It copies `script.json` + `outline.json` into a fresh per-provider work dir (so it never clobbers the original `episode.mp3`/`timing.json`), then packages to `--out`. This is the A/B driver.

**Files:**
- Modify: `src/hubed_audio_learn/cli.py`
- Create: `tests/test_retts.py`

- [ ] **Step 1: Write the failing test** — `tests/test_retts.py`

```python
"""Tests for the `retts` CLI subcommand with a fake TTS provider."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from hubed_audio_learn.cli import main
from hubed_audio_learn.schemas import Timing, TurnTiming


def _seed_work(dir_: Path, load_fixture):
    dir_.mkdir(parents=True, exist_ok=True)
    (dir_ / "script.json").write_text(json.dumps(load_fixture("sample_script.json")))
    (dir_ / "outline.json").write_text(json.dumps(load_fixture("sample_outline.json")))
    return dir_ / "script.json"


def test_retts_runs_three_stages_and_writes_output(tmp_path: Path, load_fixture):
    src = tmp_path / "src"
    script_path = _seed_work(src, load_fixture)
    out = tmp_path / "out-vibevoice"

    num_turns = len(load_fixture("sample_script.json")["turns"])
    fake_provider = MagicMock()
    fake_provider.render.return_value = (
        b"ID3\x00MP3DATA",
        Timing(turns=[TurnTiming(index=i, start_seconds=float(i)) for i in range(num_turns)]),
    )

    with patch("hubed_audio_learn.cli.load_tts_provider", return_value=fake_provider):
        rc = main(["retts", str(script_path), "--tts", "vibevoice", "--out", str(out), "--topic", "Kalman filters"])

    assert rc == 0
    fake_provider.render.assert_called_once()
    mp3s = list(out.glob("*.mp3"))
    htmls = list(out.glob("*.html"))
    manifests = list(out.glob("*.manifest.json"))
    assert len(mp3s) == 1
    assert len(htmls) == 1
    assert len(manifests) == 1
    # The original source dir is untouched (no episode.mp3 written there).
    assert not (src / "episode.mp3").exists()


def test_retts_errors_on_missing_outline(tmp_path: Path, load_fixture):
    src = tmp_path / "src"
    src.mkdir()
    (src / "script.json").write_text(json.dumps(load_fixture("sample_script.json")))
    rc = main(["retts", str(src / "script.json"), "--tts", "vibevoice", "--out", str(tmp_path / "o")])
    assert rc == 2


def test_retts_errors_on_missing_script(tmp_path: Path):
    rc = main(["retts", str(tmp_path / "nope.json"), "--tts", "gemini"])
    assert rc == 2
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_retts.py -v`
Expected: FAIL (`invalid choice: 'retts'` from argparse)

- [ ] **Step 3: Add `_cmd_retts` and register the subcommand** — `cli.py`

Add this function (e.g. after `_cmd_podcast`):

```python
def _cmd_retts(args: argparse.Namespace) -> int:
    cfg = load_config()

    script_path = Path(args.script)
    if not script_path.is_file():
        print(f"error: script not found: {script_path}", file=sys.stderr)
        return 2
    outline_path = script_path.parent / "outline.json"
    if not outline_path.is_file():
        print(f"error: outline.json must sit beside the script: {outline_path}", file=sys.stderr)
        return 2

    out_dir = Path(args.out).resolve() if args.out else script_path.parent.resolve()
    work_dir = out_dir / f".work-{args.tts}"
    work_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(script_path, work_dir / "script.json")
    shutil.copy(outline_path, work_dir / "outline.json")

    tts = load_tts_provider(
        args.tts,
        api_key=cfg.gemini_api_key,
        model=cfg.gemini_tts_model,
        vibevoice_url=cfg.vibevoice_url,
        vibevoice_asr_url=cfg.vibevoice_asr_url,
        vibevoice_timeout=cfg.vibevoice_timeout_seconds,
    )

    run_tts(work_dir=work_dir, tts=tts)
    run_html_render(work_dir=work_dir, mp3_filename="episode.mp3")
    manifest_path = run_package(
        work_dir=work_dir, output_dir=out_dir,
        topic=args.topic or "rerender", date_str=date.today().isoformat(),
        providers={"llm": "(rerender)", "tts": args.tts}, stage_durations={},
    )
    print(f"\nDone. Manifest: {manifest_path}")
    return 0
```

Register it in `_build_parser` (after the `podcast` block):

```python
    p_retts = sub.add_parser("retts", help="Re-render an existing script.json with a chosen TTS engine.")
    p_retts.add_argument("script", help="Path to an existing script.json (outline.json must sit beside it).")
    p_retts.add_argument("--tts", required=True, help="TTS provider: gemini or vibevoice.")
    p_retts.add_argument("--out", default=None, help="Output dir (default: alongside the input script).")
    p_retts.add_argument("--topic", default=None, help="Topic label for output filenames.")
    p_retts.set_defaults(func=_cmd_retts)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_retts.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Run the full suite**

Run: `pytest -q`
Expected: all tests pass

- [ ] **Step 6: Commit**

```bash
git add src/hubed_audio_learn/cli.py tests/test_retts.py
git commit -m "feat: audio-learn retts subcommand for A/B re-rendering"
```

---

## Task 6: Docs — Spark setup guide + README

Update the Spark setup guide to the as-built contract and add a short README section on the OSS TTS path.

**Files:**
- Modify: `docs/spark-vibevoice-setup.md`
- Modify: `README.md`

- [ ] **Step 1: Update `docs/spark-vibevoice-setup.md`**

Read the file first. Replace any draft `/render` request that uses a `voices` map with the as-built shape (speaker = clip name), correct the ports (TTS 8100, ASR 8200), and replace any "vLLM / OpenAI-compatible ASR" description with the custom `POST /transcribe` (multipart `audio=@file.wav`) contract returning `{"segments":[{"start_time","end_time","speaker_id","text"}],"raw_text"}`. Add a "Client config" note:

```markdown
## Client config (on the Ubuntu repo host)

    TTS_PROVIDER=vibevoice
    VIBEVOICE_URL=http://192.168.1.42:8100      # or Tailscale http://100.104.221.46:8100
    VIBEVOICE_ASR_URL=http://192.168.1.42:8200
    HOST_A_VOICE=alex                            # clip name in voices/ on the Spark
    HOST_B_VOICE=sam

Drop real reference clips into `voices/alex.wav` / `voices/sam.wav` on the Spark
(bind-mounted, no rebuild needed). Quick health check from the repo host:

    curl -sf http://192.168.1.42:8100/render -H 'content-type: application/json' \
      -d '{"turns":[{"speaker":"alex","text":"hello"}]}' -o /tmp/t.wav && echo OK
```

- [ ] **Step 2: Add a README section** — under the existing usage docs

```markdown
### OSS TTS via VibeVoice (A/B against Gemini)

With the VibeVoice services running on the Spark (see `docs/spark-vibevoice-setup.md`),
re-render any existing episode through the OSS engine and compare side by side:

    # Gemini baseline (or reuse the original artifacts)
    audio-learn retts .work/<id>/script.json --tts gemini    --out ./out-gemini --topic "Kalman filters"
    # VibeVoice
    TTS_PROVIDER=vibevoice audio-learn retts .work/<id>/script.json --tts vibevoice --out ./out-vibevoice --topic "Kalman filters"

Both produce a synced MP3 + self-contained HTML; same words and slides, only the
voice (and timing method) differ. VibeVoice timing is measured by the Spark ASR
service and aligned to the script; if ASR is unavailable it falls back to
silence-detection timing.
```

- [ ] **Step 3: Commit**

```bash
git add docs/spark-vibevoice-setup.md README.md
git commit -m "docs: as-built VibeVoice Spark contract + retts A/B usage"
```

---

## Task 7: Live provider-marked smoke test (manual, skipped in CI)

A `provider`-marked test that hits the real Spark. It is skipped by default and run manually once the Spark services are up. This is the live A/B gate.

**Files:**
- Create: `tests/test_vibevoice_live.py`

- [ ] **Step 1: Create the marked test**

```python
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
```

- [ ] **Step 2: Verify the marker exists**

Run: `grep -n "provider" pyproject.toml setup.cfg pytest.ini 2>/dev/null`
Expected: a `markers` entry registering `provider`. If absent, add to `pyproject.toml` under `[tool.pytest.ini_options]`:

```toml
markers = [
    "provider: tests that call real external providers (skipped by default)",
    "e2e: end-to-end tests",
]
```

- [ ] **Step 3: Confirm it is skipped by default**

Run: `pytest -q tests/test_vibevoice_live.py`
Expected: `1 deselected` or skipped (no network call in the default run)

- [ ] **Step 4: Commit**

```bash
git add tests/test_vibevoice_live.py pyproject.toml
git commit -m "test: live VibeVoice provider smoke test (provider-marked, manual)"
```

- [ ] **Step 5: Manual live A/B (not a code step — run once the Spark is reachable)**

```bash
# From the Ubuntu repo host, with the Spark services up:
export VIBEVOICE_URL=http://192.168.1.42:8100
export VIBEVOICE_ASR_URL=http://192.168.1.42:8200
export HOST_A_VOICE=alex HOST_B_VOICE=sam
pytest -m provider tests/test_vibevoice_live.py -v
audio-learn retts .work/f613a38bd8/script.json --tts vibevoice --out ./out-vibevoice --topic "Kalman filters"
# Open out-vibevoice/*.html and the original Gemini episode.html side by side; check slide sync.
```

---

## Self-review checklist (completed during planning)

- **Spec coverage:** `_audio.py` (spec §1), `_align.py` (§2), `vibevoice.py` (§3), Spark server doc-only (§4, §5), config (§6), `retts` (§7), data-flow A/B (Task 5 + Task 7 manual), error handling — unreachable TTS raises, ASR/low-confidence falls back (Task 4 tests). All covered.
- **Type consistency:** `align_segments_to_turns(segments, turns) -> (Timing, float)`, `decode_wav -> (np.ndarray, int, bytes)`, `VibeVoiceTTSProvider(render_url=, asr_url=, timeout_seconds=)`, `load_tts_provider(..., vibevoice_url=, vibevoice_asr_url=, vibevoice_timeout=)` — used identically across Tasks 3–7. `Turn.speaker` is `Literal["A","B"]`; provider maps A/B → voice names. `Timing`/`TurnTiming` fields (`index`, `start_seconds`) match `schemas/timing.py`.
- **Placeholder scan:** every code step contains full code; no TODO/TBD.
- **Open quality risk surfaced:** coarse ASR diarization is handled by char-interpolation in `_align` and the low-confidence fallback; verified on the first real episode in Task 7 Step 5.
```

