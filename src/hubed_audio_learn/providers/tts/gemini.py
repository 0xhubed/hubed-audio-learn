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


def _format_dialogue_prompt(script: Script) -> str:
    """Tag each turn with [S1] (host A) or [S2] (host B), one per line."""
    lines = []
    for turn in script.turns:
        tag = "[S1]" if turn.speaker == "A" else "[S2]"
        lines.append(f"{tag} {turn.text}")
    return "\n".join(lines)


class GeminiTTSProvider(TTSProvider):
    name = "gemini"
    supported_languages = ["en"]

    def __init__(self, api_key: str, model: str):
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required for the Gemini TTS provider.")
        self.api_key = api_key
        self.model = model

    def render(self, script: Script) -> tuple[bytes, Timing]:
        client = genai.Client(api_key=self.api_key)
        prompt = _format_dialogue_prompt(script)

        speech_config = genai_types.SpeechConfig(
            multi_speaker_voice_config=genai_types.MultiSpeakerVoiceConfig(
                speaker_voice_configs=[
                    genai_types.SpeakerVoiceConfig(
                        speaker="S1",
                        voice_config=genai_types.VoiceConfig(
                            prebuilt_voice_config=genai_types.PrebuiltVoiceConfig(
                                voice_name=script.host_a.voice_id.split(":")[-1],
                            )
                        ),
                    ),
                    genai_types.SpeakerVoiceConfig(
                        speaker="S2",
                        voice_config=genai_types.VoiceConfig(
                            prebuilt_voice_config=genai_types.PrebuiltVoiceConfig(
                                voice_name=script.host_b.voice_id.split(":")[-1],
                            )
                        ),
                    ),
                ]
            )
        )

        response = client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=genai_types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=speech_config,
            ),
        )

        pcm_bytes = response.candidates[0].content.parts[0].inline_data.data
        pcm_array = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0

        char_counts = [len(t.text) for t in script.turns]
        timing = _recover_turn_timings(
            pcm_array,
            sample_rate=_SAMPLE_RATE_HZ,
            num_turns=len(script.turns),
            fallback_char_counts=char_counts,
        )
        mp3 = _pcm_to_mp3(pcm_bytes)
        return mp3, timing
