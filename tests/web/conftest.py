"""Fixtures for web-layer tests."""
from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "jobs.db"


@pytest.fixture
def seeded_output_dir(tmp_path: Path) -> Path:
    """An OUTPUT_DIR containing one finished episode (manifest + artifacts)."""
    out = tmp_path / "output"
    out.mkdir()
    base = "2026-06-01-kalman-filters"
    (out / f"{base}.manifest.json").write_text(json.dumps({
        "schema_version": 1, "topic": "Kalman filters", "slug": "kalman-filters",
        "date": "2026-06-01", "providers": {"llm": "claude", "tts": "gemini"},
        "stage_durations_seconds": {"research": 1.0}, "turn_count": 50,
        "tts_character_count": 10849, "audio_duration_estimate_seconds": 541.2,
        "mp3_bytes": 6756813, "sources": [], "figures_referenced": [],
        "target_length": "medium",
    }), encoding="utf-8")
    (out / f"{base}.mp3").write_bytes(b"ID3\x00MP3")
    (out / f"{base}.html").write_text("<html>self-contained</html>", encoding="utf-8")
    (out / f"{base}.transcript.md").write_text("[00:00] Alex:\nHi\n", encoding="utf-8")
    import shutil as _shutil
    fixtures = Path(__file__).parent.parent / "fixtures"
    _shutil.copy(fixtures / "sample_outline.json", out / f"{base}.outline.json")
    _shutil.copy(fixtures / "sample_script.json", out / f"{base}.script.json")
    _shutil.copy(fixtures / "sample_timing.json", out / f"{base}.timing.json")
    return out
