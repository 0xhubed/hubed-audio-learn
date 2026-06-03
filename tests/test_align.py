"""Unit tests for ASR-segment → script-turn alignment."""
from __future__ import annotations

from hubed_audio_learn.providers.tts._align import align_segments_to_turns
from hubed_audio_learn.schemas import Turn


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
    assert [t.index for t in timing.turns] == list(range(len(turns)))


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


def test_empty_turns_yields_zero_confidence():
    segments = [{"start_time": 0.0, "end_time": 2.0, "text": "something"}]
    timing, confidence = align_segments_to_turns(segments, [])
    assert confidence == 0.0
    assert timing.turns == []


def test_repeated_identical_short_turns_get_distinct_starts():
    segments = [{"start_time": 0.0, "end_time": 3.0, "text": "thanks thanks"}]
    turns = _turns("Thanks.", "Thanks.")
    timing, confidence = align_segments_to_turns(segments, turns)
    assert confidence == 1.0
    assert timing.turns[0].start_seconds < timing.turns[1].start_seconds
