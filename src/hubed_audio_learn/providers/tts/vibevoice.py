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
# Tuned via live A/B (2026-06-04): at cfg_scale 1.3 VibeVoice hallucinated
# background music at speaker turn boundaries. Raising cfg_scale to >=1.6
# (tighter text adherence) removed the music; ddpm_steps 25 sharpens the audio.
_DEFAULT_CFG_SCALE = 1.6
_DEFAULT_DDPM_STEPS = 25
_MULTIPART_BOUNDARY = "----hubedaudiolearnboundary"


class VibeVoiceTTSProvider(TTSProvider):
    name = "vibevoice"
    supported_languages = ["en"]

    def __init__(self, *, render_url: str, asr_url: str, timeout_seconds: int = 2400):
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
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(512).decode("utf-8", errors="replace")
            except Exception:
                body = ""
            raise RuntimeError(
                f"VibeVoice render failed at {render_url} (HTTP {exc.code}): {body}"
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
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
            response = json.loads(raw)
            segments = response.get("segments", []) if isinstance(response, dict) else []
            timing, confidence = align_segments_to_turns(segments, script.turns)
            if confidence >= _CONFIDENCE_THRESHOLD:
                return timing
            logger.warning(
                "VibeVoice ASR alignment confidence %.2f < %.2f; using fallback timing.",
                confidence, _CONFIDENCE_THRESHOLD,
            )
        except (urllib.error.URLError, ConnectionError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("VibeVoice ASR timing unavailable (%s); using fallback timing.", exc)

        char_counts = [len(t.text) for t in script.turns]
        return _recover_turn_timings(
            samples, sample_rate=sample_rate, num_turns=len(script.turns),
            fallback_char_counts=char_counts,
        )
