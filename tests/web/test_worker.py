"""Worker unit tests with a fake pipeline (no providers)."""
from __future__ import annotations

import hubed_audio_learn.web.worker as worker_mod
from hubed_audio_learn.config import Config
from hubed_audio_learn.pipeline.runner import PipelineResult, PipelineCancelled
from hubed_audio_learn.web.store import JobStore
from hubed_audio_learn.web.worker import Worker


def _cfg(tmp_path):
    return Config(output_dir=tmp_path / "out", work_dir=tmp_path / "work")


def test_process_one_marks_done(tmp_path, monkeypatch, db_path):
    store = JobStore(db_path)
    cfg = _cfg(tmp_path)

    def fake_run_pipeline(*, on_event=None, should_cancel=None, **kwargs):
        on_event("research", "start")
        on_event("research", "done", elapsed_seconds=1.0)
        return PipelineResult(base="2026-06-01-t",
                              manifest_path=tmp_path / "2026-06-01-t.manifest.json",
                              stage_durations={"research": 1.0})

    (tmp_path / "2026-06-01-t.manifest.json").write_text('{"topic": "t"}')
    monkeypatch.setattr(worker_mod, "run_pipeline", fake_run_pipeline)

    job_id = store.create_job(topic="t", prompt=None, length="m", mode="podcast",
                              provider_llm="claude", provider_tts="gemini")
    worker = Worker(cfg=cfg, store=store)
    worker.process_one(job_id)

    job = store.get_job(job_id)
    assert job["status"] == "done"
    assert job["base"] == "2026-06-01-t"


def test_process_one_marks_failed(tmp_path, monkeypatch, db_path):
    store = JobStore(db_path)
    cfg = _cfg(tmp_path)

    def boom(**kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(worker_mod, "run_pipeline", boom)
    job_id = store.create_job(topic="t", prompt=None, length="m", mode="podcast",
                              provider_llm="claude", provider_tts="gemini")
    Worker(cfg=cfg, store=store).process_one(job_id)

    job = store.get_job(job_id)
    assert job["status"] == "failed"
    assert "provider down" in job["error"]


def test_process_one_honors_cancel(tmp_path, monkeypatch, db_path):
    store = JobStore(db_path)
    cfg = _cfg(tmp_path)

    def cancelled(*, should_cancel=None, **kwargs):
        raise PipelineCancelled("research")

    monkeypatch.setattr(worker_mod, "run_pipeline", cancelled)
    job_id = store.create_job(topic="t", prompt=None, length="m", mode="podcast",
                              provider_llm="claude", provider_tts="gemini")
    store.request_cancel(job_id)
    Worker(cfg=cfg, store=store).process_one(job_id)

    assert store.get_job(job_id)["status"] == "cancelled"
