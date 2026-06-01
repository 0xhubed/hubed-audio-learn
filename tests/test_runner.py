"""Pipeline orchestrator unit tests (no live providers)."""
from __future__ import annotations

from pathlib import Path

import hubed_audio_learn.pipeline.runner as runner_mod
from hubed_audio_learn.config import Config
from hubed_audio_learn.pipeline.runner import run_pipeline


def test_run_pipeline_runs_stages_in_order_and_reports_events(tmp_path, monkeypatch):
    cfg = Config(output_dir=tmp_path / "out", work_dir=tmp_path / "work")
    calls: list[str] = []
    events: list[tuple[str, str]] = []
    done_data: list[dict] = []

    def record(stage, phase, **data):
        events.append((stage, phase))
        if phase == "done":
            done_data.append(data)

    monkeypatch.setattr(runner_mod, "load_llm_provider", lambda *a, **k: object())
    monkeypatch.setattr(runner_mod, "load_tts_provider", lambda *a, **k: object())
    for name in ("run_research", "run_outline", "run_script", "run_tts", "run_html_render"):
        monkeypatch.setattr(runner_mod, name,
                            lambda *a, _n=name, **k: calls.append(_n))

    def fake_package(**kwargs):
        calls.append("run_package")
        p = kwargs["output_dir"] / "2026-06-01-test-topic.manifest.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}", encoding="utf-8")
        return p

    monkeypatch.setattr(runner_mod, "run_package", fake_package)

    result = run_pipeline(
        cfg=cfg, topic="test topic", prompt=None, docs=[], length="medium",
        date_str="2026-06-01",
        on_event=record,
    )

    assert calls == ["run_research", "run_outline", "run_script", "run_tts",
                     "run_html_render", "run_package"]
    assert result.base == "2026-06-01-test-topic"
    assert result.manifest_path.name == "2026-06-01-test-topic.manifest.json"
    assert ("research", "start") in events
    assert ("package", "done") in events
    assert set(result.stage_durations) == {"research", "outline", "script",
                                            "tts", "html_render", "package"}
    # done events carry the stage's elapsed time
    assert all("elapsed_seconds" in d for d in done_data)
    assert len(done_data) == 6
