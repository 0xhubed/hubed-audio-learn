"""Player and media route tests."""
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


def _done_job_id(client):
    return client.app.state.store.list_jobs()[0]["id"]


def test_player_renders_with_streaming_src(client):
    job_id = _done_job_id(client)
    r = client.get(f"/episode/{job_id}")
    assert r.status_code == 200
    assert f'src="/media/{job_id}/audio"' in r.text


def test_audio_full_request(client):
    job_id = _done_job_id(client)
    r = client.get(f"/media/{job_id}/audio")
    assert r.status_code == 200
    assert r.content == b"ID3\x00MP3"


def test_audio_range_request_returns_206(client):
    job_id = _done_job_id(client)
    r = client.get(f"/media/{job_id}/audio", headers={"Range": "bytes=0-1"})
    assert r.status_code == 206
    assert r.headers["content-range"].startswith("bytes 0-1/")
    assert r.content == b"ID"


def test_download_missing_artifact_404(client):
    job_id = _done_job_id(client)
    r = client.get(f"/media/{job_id}/download/nope")
    assert r.status_code == 404
