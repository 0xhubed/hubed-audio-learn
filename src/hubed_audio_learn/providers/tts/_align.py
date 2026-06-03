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

from hubed_audio_learn.schemas import Timing, Turn, TurnTiming

_MATCH_PREFIX_CHARS = 40  # match on a leading slice to tolerate ASR tail drift


def _norm(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def align_segments_to_turns(segments: list[dict], turns: list[Turn]) -> tuple[Timing, float]:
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
            # Advance only past what we actually matched (the probe). The full needle
            # tail is unverified, so advancing by len(needle) can overshoot when ASR
            # drops a long turn's tail; find()'s forward scan recovers the remainder.
            search_cursor = pos + len(probe)
            matched += 1

    # Enforce monotonic non-decreasing starts.
    for i in range(1, len(starts)):
        if starts[i] < starts[i - 1]:
            starts[i] = starts[i - 1]

    confidence = (matched / len(turns)) if turns else 0.0
    timing = Timing(turns=[TurnTiming(index=i, start_seconds=s) for i, s in enumerate(starts)])
    return timing, confidence
