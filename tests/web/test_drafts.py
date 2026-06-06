"""Draft flow route tests (fake LLM injected on app.state)."""
from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from hubed_audio_learn.config import Config
from hubed_audio_learn.web.app import create_app


class FakeLLM:
    name = "fake"

    def __init__(self, replies):
        self._replies = list(replies)

    def generate(self, prompt, *, allowed_tools=None, timeout_seconds=600):
        return self._replies.pop(0)


@pytest.fixture
def client(tmp_path, seeded_output_dir):
    cfg = Config(output_dir=seeded_output_dir, work_dir=tmp_path / "work",
                 ui_password="s3cret", ui_data_dir=tmp_path / "data")
    app = create_app(cfg, secret="test-secret", start_worker=False)
    with TestClient(app) as c:
        c.post("/login", data={"password": "s3cret"})
        yield c


def test_new_form_renders(client):
    r = client.get("/new")
    assert r.status_code == 200
    assert 'action="/drafts"' in r.text


def test_create_draft_with_upload(client, tmp_path):
    r = client.post("/drafts",
                    data={"topic": "Kalman filters", "length": "m",
                          "urls": "https://example.com"},
                    files={"files": ("notes.md", b"# notes", "text/markdown")},
                    follow_redirects=False)
    assert r.status_code == 302
    draft_id = r.headers["location"].rsplit("/", 1)[-1]
    draft = client.app.state.store.get_draft(draft_id)
    assert draft["topic"] == "Kalman filters"
    assert json.loads(draft["urls"]) == ["https://example.com"]
    saved = json.loads(draft["doc_paths"])
    assert saved and saved[0].endswith("notes.md")


def test_create_draft_requires_topic(client):
    r = client.post("/drafts", data={"topic": "", "length": "m"})
    assert r.status_code == 400


def test_create_draft_rejects_bad_url(client):
    r = client.post("/drafts",
                    data={"topic": "t", "length": "m", "urls": "not-a-url"})
    assert r.status_code == 400


def test_post_message_appends_and_returns_partial(client):
    client.app.state.llm = FakeLLM(["What's the audience?"])
    draft_id = client.post("/drafts", data={"topic": "t", "length": "m"},
                           follow_redirects=False).headers["location"].rsplit("/", 1)[-1]
    r = client.post(f"/drafts/{draft_id}/messages",
                    data={"message": "focus on intuition"})
    assert r.status_code == 200
    assert "focus on intuition" in r.text
    # The apostrophe is HTML-escaped in the template output.
    assert "What&#39;s the audience?" in r.text
    transcript = json.loads(client.app.state.store.get_draft(draft_id)["transcript"])
    assert [m["role"] for m in transcript] == ["user", "assistant"]


def test_brief_then_generate_creates_job(client):
    brief_json = json.dumps({
        "topic": "Kalman filters", "angle": "intuition", "audience": "MLEs",
        "depth": "intro", "must_cover": ["predict/update"], "exclude": [],
        "sources": [], "length": "medium"})
    client.app.state.llm = FakeLLM([brief_json])
    draft_id = client.post("/drafts", data={"topic": "Kalman filters", "length": "m"},
                           follow_redirects=False).headers["location"].rsplit("/", 1)[-1]

    rb = client.post(f"/drafts/{draft_id}/brief")
    assert rb.status_code == 200
    assert "Kalman filters" in rb.text
    assert client.app.state.store.get_draft(draft_id)["status"] == "briefed"

    rg = client.post(f"/drafts/{draft_id}/generate", follow_redirects=False)
    assert rg.status_code == 302
    assert "/jobs/" in rg.headers["location"]
    job_id = rg.headers["location"].rsplit("/", 1)[-1]
    job = client.app.state.store.get_job(job_id)
    assert job["topic"] == "Kalman filters"
    assert "predict/update" in job["prompt"]
    assert client.app.state.store.get_draft(draft_id)["status"] == "submitted"


def test_message_turn_error_is_inline(client):
    class BoomLLM:
        name = "boom"
        def generate(self, *a, **k):
            raise RuntimeError("claude exploded")
    client.app.state.llm = BoomLLM()
    draft_id = client.post("/drafts", data={"topic": "t", "length": "m"},
                           follow_redirects=False).headers["location"].rsplit("/", 1)[-1]
    r = client.post(f"/drafts/{draft_id}/messages", data={"message": "hi"})
    assert r.status_code == 200
    assert "claude exploded" in r.text
    transcript = json.loads(client.app.state.store.get_draft(draft_id)["transcript"])
    assert [m["role"] for m in transcript] == ["user"]


def test_generate_twice_returns_409(client):
    brief_json = json.dumps({
        "topic": "t", "angle": "a", "audience": "x", "depth": "d",
        "must_cover": [], "exclude": [], "sources": [], "length": "medium"})
    client.app.state.llm = FakeLLM([brief_json])
    draft_id = client.post("/drafts", data={"topic": "t", "length": "m"},
                           follow_redirects=False).headers["location"].rsplit("/", 1)[-1]
    client.post(f"/drafts/{draft_id}/brief")
    first = client.post(f"/drafts/{draft_id}/generate", follow_redirects=False)
    assert first.status_code == 302
    second = client.post(f"/drafts/{draft_id}/generate", follow_redirects=False)
    assert second.status_code == 409


def test_upload_error_cleans_up_draft(client):
    store = client.app.state.store
    with store._conn() as c:
        before = c.execute("SELECT COUNT(*) AS n FROM drafts").fetchone()["n"]
    r = client.post("/drafts", data={"topic": "t", "length": "m"},
                    files={"files": ("evil.exe", b"x", "application/octet-stream")},
                    follow_redirects=False)
    assert r.status_code == 400
    with store._conn() as c:
        after = c.execute("SELECT COUNT(*) AS n FROM drafts").fetchone()["n"]
    assert after == before  # the rejected draft must not be left orphaned


def test_draft_routes_require_auth(tmp_path, seeded_output_dir):
    cfg = Config(output_dir=seeded_output_dir, work_dir=tmp_path / "work",
                 ui_password="s3cret", ui_data_dir=tmp_path / "data")
    app = create_app(cfg, secret="test-secret", start_worker=False)
    with TestClient(app) as c:  # no login
        r = c.get("/new", follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["location"].endswith("/login")
