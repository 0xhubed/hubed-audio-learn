"""CLI unit tests — exercise argparse + dispatch without real providers."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from hubed_audio_learn import cli
from hubed_audio_learn.config import Config


def test_version_command_prints_version(capsys):
    rc = cli.main(["version"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "0.1.0" in out


def test_doctor_reports_config(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.chdir(tmp_path)
    with patch("hubed_audio_learn.cli.shutil.which", return_value="/usr/local/bin/claude"):
        rc = cli.main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "GEMINI_API_KEY: set" in out
    assert "claude binary:" in out


def test_doctor_flags_missing_gemini_key(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    with patch("hubed_audio_learn.cli.shutil.which", return_value=None):
        rc = cli.main(["doctor"])
    out = capsys.readouterr().out
    assert rc != 0
    assert "GEMINI_API_KEY: MISSING" in out
    assert "claude binary: NOT FOUND" in out


def test_podcast_command_invokes_pipeline_stages(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.chdir(tmp_path)
    output_dir = tmp_path / "out"

    fake_cfg = Config(
        gemini_api_key="x",
        output_dir=output_dir.resolve(),
        work_dir=(tmp_path / "work").resolve(),
    )

    from hubed_audio_learn.pipeline.runner import PipelineResult

    fake_result = PipelineResult(
        base="2026-06-01-kalman-filters",
        manifest_path=output_dir / "2026-06-01-kalman-filters.manifest.json",
        stage_durations={"research": 0.1, "outline": 0.1, "script": 0.1,
                         "tts": 0.1, "html_render": 0.1, "package": 0.1},
    )

    with patch("hubed_audio_learn.cli.load_config", return_value=fake_cfg), \
         patch("hubed_audio_learn.cli.run_pipeline", return_value=fake_result) as mock_pipeline:

        rc = cli.main(["podcast", "Kalman filters", "--length", "medium"])

    assert rc == 0
    mock_pipeline.assert_called_once_with(
        cfg=fake_cfg,
        topic="Kalman filters",
        prompt=None,
        docs=[],
        length="medium",
    )


def test_podcast_classifies_inputs_into_topic_and_docs(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.chdir(tmp_path)
    doc = tmp_path / "note.md"
    doc.write_text("hello")

    topic, docs = cli._classify_inputs(["Kalman", "filters", str(doc)])
    assert topic == "Kalman filters"
    assert docs == [doc]


def test_podcast_rejects_empty_topic(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.chdir(tmp_path)
    doc = tmp_path / "note.md"
    doc.write_text("hi")
    rc = cli.main(["podcast", str(doc)])
    assert rc != 0
    err = capsys.readouterr().err
    assert "topic" in err.lower()
