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
    assert list(out.rglob("episode.mp3")) == []


def test_retts_errors_on_missing_outline(tmp_path: Path, load_fixture):
    src = tmp_path / "src"
    src.mkdir()
    (src / "script.json").write_text(json.dumps(load_fixture("sample_script.json")))
    rc = main(["retts", str(src / "script.json"), "--tts", "vibevoice", "--out", str(tmp_path / "o")])
    assert rc == 2


def test_retts_errors_on_missing_script(tmp_path: Path):
    rc = main(["retts", str(tmp_path / "nope.json"), "--tts", "gemini"])
    assert rc == 2


def test_retts_errors_on_unknown_provider(tmp_path: Path, load_fixture):
    src = tmp_path / "src"
    script_path = _seed_work(src, load_fixture)
    rc = main(["retts", str(script_path), "--tts", "nonexistent", "--out", str(tmp_path / "o")])
    assert rc == 2


def test_retts_restamps_voice_ids_for_chosen_engine(tmp_path: Path, load_fixture, monkeypatch):
    monkeypatch.setenv("HOST_A_VOICE", "alex")
    monkeypatch.setenv("HOST_B_VOICE", "sam")
    src = tmp_path / "src"
    script_path = _seed_work(src, load_fixture)  # fixture carries gemini:Charon / gemini:Leda
    out = tmp_path / "out"

    captured = {}
    num_turns = len(load_fixture("sample_script.json")["turns"])

    def _render(script):
        captured["a"] = script.host_a.voice_id
        captured["b"] = script.host_b.voice_id
        return (
            b"ID3\x00MP3DATA",
            Timing(turns=[TurnTiming(index=i, start_seconds=float(i)) for i in range(num_turns)]),
        )

    fake_provider = MagicMock()
    fake_provider.render.side_effect = _render

    with patch("hubed_audio_learn.cli.load_tts_provider", return_value=fake_provider):
        rc = main(["retts", str(script_path), "--tts", "vibevoice", "--out", str(out)])

    assert rc == 0
    assert captured["a"] == "vibevoice:alex"
    assert captured["b"] == "vibevoice:sam"
