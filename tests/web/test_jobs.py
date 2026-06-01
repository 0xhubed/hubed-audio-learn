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


def test_create_job_redirects_to_status(client):
    r = client.post("/jobs", data={"topic": "Diffusion models", "length": "m"},
                    follow_redirects=False)
    assert r.status_code == 302
    assert "/jobs/" in r.headers["location"]


def test_create_job_requires_topic(client):
    r = client.post("/jobs", data={"topic": "", "length": "m"})
    assert r.status_code == 400


def test_status_page_renders(client):
    loc = client.post("/jobs", data={"topic": "Topic", "length": "m"},
                      follow_redirects=False).headers["location"]
    r = client.get(loc)
    assert r.status_code == 200
    assert "Topic" in r.text


def test_cancel_sets_flag(client):
    loc = client.post("/jobs", data={"topic": "Topic", "length": "m"},
                      follow_redirects=False).headers["location"]
    job_id = loc.rsplit("/", 1)[-1]
    client.post(f"/jobs/{job_id}/cancel")
    assert client.app.state.store.is_cancel_requested(job_id) is True
