"""Job store unit tests."""
from __future__ import annotations

import json

from hubed_audio_learn.web.store import JobStore


def test_create_and_get_job(db_path):
    store = JobStore(db_path)
    job_id = store.create_job(topic="Kalman filters", prompt=None, length="m",
                              mode="podcast", provider_llm="claude",
                              provider_tts="gemini")
    job = store.get_job(job_id)
    assert job["status"] == "queued"
    assert job["topic"] == "Kalman filters"
    assert job["current_stage"] is None


def test_status_transitions(db_path):
    store = JobStore(db_path)
    job_id = store.create_job(topic="t", prompt=None, length="m", mode="podcast",
                              provider_llm="claude", provider_tts="gemini")
    store.set_running(job_id, stage="research")
    assert store.get_job(job_id)["status"] == "running"
    assert store.get_job(job_id)["current_stage"] == "research"
    store.append_event(job_id, stage="research", phase="done")
    log = json.loads(store.get_job(job_id)["log"])
    assert log[-1]["stage"] == "research"
    store.set_done(job_id, base="2026-06-01-t", manifest={"topic": "t"},
                   stage_durations={"research": 1.0})
    done = store.get_job(job_id)
    assert done["status"] == "done"
    assert done["base"] == "2026-06-01-t"


def test_set_failed_records_error(db_path):
    store = JobStore(db_path)
    job_id = store.create_job(topic="t", prompt=None, length="m", mode="podcast",
                              provider_llm="claude", provider_tts="gemini")
    store.set_failed(job_id, error="boom")
    job = store.get_job(job_id)
    assert job["status"] == "failed"
    assert job["error"] == "boom"


def test_mark_running_as_interrupted(db_path):
    store = JobStore(db_path)
    job_id = store.create_job(topic="t", prompt=None, length="m", mode="podcast",
                              provider_llm="claude", provider_tts="gemini")
    store.set_running(job_id, stage="tts")
    store.mark_running_as_interrupted()
    assert store.get_job(job_id)["status"] == "interrupted"


def test_backfill_from_output_dir_is_idempotent(db_path, seeded_output_dir):
    store = JobStore(db_path)
    n1 = store.backfill_from_output_dir(seeded_output_dir)
    n2 = store.backfill_from_output_dir(seeded_output_dir)
    assert n1 == 1
    assert n2 == 0
    jobs = store.list_jobs()
    assert len(jobs) == 1
    assert jobs[0]["status"] == "done"
    assert jobs[0]["base"] == "2026-06-01-kalman-filters"
    assert jobs[0]["topic"] == "Kalman filters"


def test_cancel_flag(db_path):
    store = JobStore(db_path)
    job_id = store.create_job(topic="t", prompt=None, length="m", mode="podcast",
                              provider_llm="claude", provider_tts="gemini")
    assert store.is_cancel_requested(job_id) is False
    store.request_cancel(job_id)
    assert store.is_cancel_requested(job_id) is True


def test_create_and_get_draft(db_path):
    store = JobStore(db_path)
    draft_id = store.create_draft(topic="Kalman filters", length="m",
                                  doc_paths=["/tmp/a.pdf"],
                                  urls=["https://example.com"])
    d = store.get_draft(draft_id)
    assert d["topic"] == "Kalman filters"
    assert d["status"] == "open"
    assert json.loads(d["doc_paths"]) == ["/tmp/a.pdf"]
    assert json.loads(d["urls"]) == ["https://example.com"]
    assert json.loads(d["transcript"]) == []
    assert d["brief"] is None


def test_append_message_accumulates(db_path):
    store = JobStore(db_path)
    draft_id = store.create_draft(topic="t", length="m")
    store.append_message(draft_id, role="user", content="hi")
    store.append_message(draft_id, role="assistant", content="hello")
    transcript = json.loads(store.get_draft(draft_id)["transcript"])
    assert [m["role"] for m in transcript] == ["user", "assistant"]
    assert transcript[0]["content"] == "hi"


def test_set_brief_and_mark_submitted(db_path):
    store = JobStore(db_path)
    draft_id = store.create_draft(topic="t", length="m")
    store.set_brief(draft_id, brief={"topic": "t", "length": "medium"})
    d = store.get_draft(draft_id)
    assert d["status"] == "briefed"
    assert json.loads(d["brief"])["length"] == "medium"
    store.mark_submitted(draft_id)
    assert store.get_draft(draft_id)["status"] == "submitted"


def test_get_missing_draft_returns_none(db_path):
    store = JobStore(db_path)
    assert store.get_draft("nope") is None


def test_set_doc_paths_updates(db_path):
    store = JobStore(db_path)
    draft_id = store.create_draft(topic="t", length="m")
    store.set_doc_paths(draft_id, ["/u/a.pdf", "/u/b.md"])
    assert json.loads(store.get_draft(draft_id)["doc_paths"]) == ["/u/a.pdf", "/u/b.md"]


def test_delete_draft_removes(db_path):
    store = JobStore(db_path)
    draft_id = store.create_draft(topic="t", length="m")
    store.delete_draft(draft_id)
    assert store.get_draft(draft_id) is None
