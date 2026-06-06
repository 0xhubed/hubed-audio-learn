"""Job create/status/cancel route tests."""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from hubed_audio_learn.config import Config
from hubed_audio_learn.web.app import create_app


@pytest.fixture
def client(tmp_path, seeded_output_dir):
    cfg = Config(output_dir=seeded_output_dir, work_dir=tmp_path / "work",
                 ui_password="s3cret", ui_data_dir=tmp_path / "data")
    app = create_app(cfg, secret="test-secret", start_worker=False)
    with TestClient(app) as c:
        c.post("/login", data={"password": "s3cret"})
        yield c


def _make_job(client, topic="Topic"):
    return client.app.state.store.create_job(
        topic=topic, prompt=None, length="m", mode="podcast",
        provider_llm="claude", provider_tts="gemini")


def test_status_page_renders(client):
    job_id = _make_job(client)
    r = client.get(f"/jobs/{job_id}")
    assert r.status_code == 200
    assert "Topic" in r.text


def test_cancel_sets_flag(client):
    job_id = _make_job(client)
    client.post(f"/jobs/{job_id}/cancel")
    assert client.app.state.store.is_cancel_requested(job_id) is True


def test_missing_job_is_404(client):
    r = client.get("/jobs/does-not-exist")
    assert r.status_code == 404
