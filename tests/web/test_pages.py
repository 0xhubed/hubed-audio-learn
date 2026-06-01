"""Page-level tests via the Starlette TestClient."""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from hubed_audio_learn.config import Config
from hubed_audio_learn.web.app import create_app


@pytest.fixture
def app_client(tmp_path, seeded_output_dir):
    cfg = Config(output_dir=seeded_output_dir, work_dir=tmp_path / "work",
                 ui_password="s3cret", ui_data_dir=tmp_path / "data")
    app = create_app(cfg, secret="test-secret", start_worker=False)
    with TestClient(app) as client:
        yield client


def _login(client):
    return client.post("/login", data={"password": "s3cret"}, follow_redirects=False)


def test_requires_login(app_client):
    r = app_client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"].endswith("/login")


def test_login_wrong_password(app_client):
    r = app_client.post("/login", data={"password": "nope"})
    assert "Incorrect" in r.text


def test_browse_lists_backfilled_episode(app_client):
    _login(app_client)
    r = app_client.get("/")
    assert r.status_code == 200
    assert "Kalman filters" in r.text


def test_new_form_shows_disabled_controls(app_client):
    _login(app_client)
    r = app_client.get("/new")
    assert r.status_code == 200
    assert "OSS / DGX Spark" in r.text
    assert "<fieldset disabled>" in r.text
    assert "Explainer (single narrator)" in r.text
