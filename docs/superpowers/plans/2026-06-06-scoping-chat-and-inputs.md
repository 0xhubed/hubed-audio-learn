# Scoping Chat & Document/URL Inputs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add document/URL inputs and an open-ended scoping chat with Claude to the web UI; the chat summarizes into a confirmable brief that drives the existing generation pipeline, replacing the quick "topic → generate" path.

**Architecture:** A new `drafts` SQLite table holds inputs + chat transcript + brief. A `ScopingChat` service replays the transcript into one `claude --print` prompt per turn (live `WebFetch`/`WebSearch`/`Read` tools). On confirm, the brief renders to a markdown prompt and creates a normal `job`, after which the existing worker/pipeline/SSE path is unchanged.

**Tech Stack:** Python, FastAPI/Starlette, Jinja2 templates + htmx, SQLite, pydantic, pytest. Spec: `docs/superpowers/specs/2026-06-06-scoping-chat-and-inputs-design.md`.

---

## File Structure

- Create `src/hubed_audio_learn/schemas/brief.py` — `ScopeBrief` pydantic model.
- Modify `src/hubed_audio_learn/schemas/__init__.py` — export `ScopeBrief`.
- Modify `src/hubed_audio_learn/web/store.py` — `drafts` table + draft methods.
- Create `src/hubed_audio_learn/web/uploads.py` — upload/URL validation + save helpers.
- Create `src/hubed_audio_learn/prompts/scoping_system.txt` and `brief_extract.txt`.
- Create `src/hubed_audio_learn/web/chat.py` — `ScopingChat` service + `render_brief`.
- Modify `src/hubed_audio_learn/web/app.py` — build `app.state.llm`; register drafts router.
- Create `src/hubed_audio_learn/web/routes/drafts.py` — the six draft routes.
- Modify `src/hubed_audio_learn/web/routes/pages.py` — remove `GET /new` (moves to drafts).
- Modify `src/hubed_audio_learn/web/routes/jobs.py` — remove the quick `POST /jobs`.
- Rework `src/hubed_audio_learn/web/templates/new.html`; create `chat.html`, `_message.html`, `_brief.html`.
- Create tests: `tests/test_brief_schema.py`, `tests/web/test_uploads.py`, `tests/web/test_chat.py`, `tests/web/test_drafts.py`; modify `tests/web/test_store.py`, `tests/web/test_jobs.py`.

---

## Task 1: `ScopeBrief` schema

**Files:**
- Create: `src/hubed_audio_learn/schemas/brief.py`
- Modify: `src/hubed_audio_learn/schemas/__init__.py`
- Test: `tests/test_brief_schema.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_brief_schema.py
"""ScopeBrief schema tests."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from hubed_audio_learn.schemas import ScopeBrief


def test_valid_brief_parses():
    b = ScopeBrief(
        topic="Kalman filters",
        angle="intuition before math",
        audience="ML engineers",
        depth="intermediate",
        must_cover=["predict/update cycle"],
        exclude=["full derivation"],
        sources=["paper.pdf", "https://example.com"],
        length="medium",
    )
    assert b.topic == "Kalman filters"
    assert b.length == "medium"
    assert b.must_cover == ["predict/update cycle"]


def test_list_fields_default_empty():
    b = ScopeBrief(topic="t", angle="a", audience="x", depth="d", length="short")
    assert b.must_cover == []
    assert b.exclude == []
    assert b.sources == []


def test_bad_length_rejected():
    with pytest.raises(ValidationError):
        ScopeBrief(topic="t", angle="a", audience="x", depth="d", length="enormous")


def test_extra_fields_forbidden():
    with pytest.raises(ValidationError):
        ScopeBrief(topic="t", angle="a", audience="x", depth="d",
                   length="short", surprise="no")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_brief_schema.py -v`
Expected: FAIL with `ImportError: cannot import name 'ScopeBrief'`.

- [ ] **Step 3: Create the schema**

```python
# src/hubed_audio_learn/schemas/brief.py
"""Schema for the scoping-chat brief that drives generation."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ScopeBrief(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str
    angle: str
    audience: str
    depth: str
    must_cover: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    length: Literal["short", "medium", "long"]
```

- [ ] **Step 4: Export it**

Add to `src/hubed_audio_learn/schemas/__init__.py` (follow the existing import/`__all__` pattern in that file):

```python
from hubed_audio_learn.schemas.brief import ScopeBrief
```

and add `"ScopeBrief"` to its `__all__` list.

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_brief_schema.py -v`
Expected: PASS (4 tests).

- [ ] **Step 6: Commit**

```bash
git add src/hubed_audio_learn/schemas/brief.py src/hubed_audio_learn/schemas/__init__.py tests/test_brief_schema.py
git commit -m "feat: add ScopeBrief schema for scoping chat"
```

---

## Task 2: `drafts` table + store methods

**Files:**
- Modify: `src/hubed_audio_learn/web/store.py`
- Test: `tests/web/test_store.py`

- [ ] **Step 1: Write the failing test (append to `tests/web/test_store.py`)**

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/web/test_store.py -k draft -v`
Expected: FAIL with `AttributeError: 'JobStore' object has no attribute 'create_draft'`.

- [ ] **Step 3: Add the drafts table to `_SCHEMA`**

In `src/hubed_audio_learn/web/store.py`, append this `CREATE TABLE` to the `_SCHEMA` string (after the `jobs` table, before the closing `"""`):

```sql
CREATE TABLE IF NOT EXISTS drafts (
  id          TEXT PRIMARY KEY,
  created_at  REAL NOT NULL,
  updated_at  REAL NOT NULL,
  topic       TEXT,
  length      TEXT NOT NULL,
  doc_paths   TEXT NOT NULL DEFAULT '[]',
  urls        TEXT NOT NULL DEFAULT '[]',
  transcript  TEXT NOT NULL DEFAULT '[]',
  brief       TEXT,
  status      TEXT NOT NULL DEFAULT 'open'
);
```

- [ ] **Step 4: Add the draft methods to `JobStore`**

Add these methods to the `JobStore` class in `src/hubed_audio_learn/web/store.py`:

```python
    def create_draft(self, *, topic: str, length: str,
                     doc_paths: Optional[list[str]] = None,
                     urls: Optional[list[str]] = None) -> str:
        draft_id = uuid.uuid4().hex
        now = time.time()
        with self._conn() as c:
            c.execute(
                """INSERT INTO drafts (id, created_at, updated_at, topic, length,
                       doc_paths, urls, transcript, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, '[]', 'open')""",
                (draft_id, now, now, topic, length,
                 json.dumps(doc_paths or []), json.dumps(urls or [])),
            )
        return draft_id

    def get_draft(self, draft_id: str) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM drafts WHERE id = ?",
                            (draft_id,)).fetchone()
        return dict(row) if row else None

    def append_message(self, draft_id: str, *, role: str, content: str) -> None:
        with self._conn() as c:
            row = c.execute("SELECT transcript FROM drafts WHERE id = ?",
                            (draft_id,)).fetchone()
            transcript = json.loads(row["transcript"]) if row else []
            transcript.append({"ts": time.time(), "role": role, "content": content})
            c.execute("UPDATE drafts SET transcript = ?, updated_at = ? WHERE id = ?",
                      (json.dumps(transcript), time.time(), draft_id))

    def set_brief(self, draft_id: str, *, brief: dict) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE drafts SET brief = ?, status = 'briefed', updated_at = ? WHERE id = ?",
                (json.dumps(brief), time.time(), draft_id))

    def mark_submitted(self, draft_id: str) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE drafts SET status = 'submitted', updated_at = ? WHERE id = ?",
                (time.time(), draft_id))
```

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/bin/pytest tests/web/test_store.py -v`
Expected: PASS (existing job tests + 4 new draft tests).

- [ ] **Step 6: Commit**

```bash
git add src/hubed_audio_learn/web/store.py tests/web/test_store.py
git commit -m "feat: add drafts table and store methods"
```

---

## Task 3: Upload + URL validation helpers

**Files:**
- Create: `src/hubed_audio_learn/web/uploads.py`
- Test: `tests/web/test_uploads.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/web/test_uploads.py
"""Upload and URL validation helpers."""
from __future__ import annotations

import pytest

from hubed_audio_learn.web.uploads import (UploadError, sanitize_filename,
                                           save_upload, split_urls)


def test_split_urls_keeps_valid_flags_invalid():
    valid, invalid = split_urls("https://a.com\nhttp://b.org\nnot a url\nftp://x")
    assert valid == ["https://a.com", "http://b.org"]
    assert invalid == ["not a url", "ftp://x"]


def test_split_urls_blank_input():
    assert split_urls("") == ([], [])
    assert split_urls("   \n  ") == ([], [])


def test_sanitize_filename_strips_paths():
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("my notes.pdf") == "my notes.pdf"


def test_save_upload_writes_allowed_file(tmp_path):
    path = save_upload(filename="notes.md", data=b"# hi", dest_dir=tmp_path)
    assert path.endswith("notes.md")
    assert (tmp_path / "notes.md").read_bytes() == b"# hi"


def test_save_upload_rejects_bad_extension(tmp_path):
    with pytest.raises(UploadError):
        save_upload(filename="evil.exe", data=b"x", dest_dir=tmp_path)


def test_save_upload_rejects_oversize(tmp_path):
    from hubed_audio_learn.web.uploads import MAX_UPLOAD_BYTES
    with pytest.raises(UploadError):
        save_upload(filename="big.pdf", data=b"x" * (MAX_UPLOAD_BYTES + 1),
                    dest_dir=tmp_path)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/web/test_uploads.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'hubed_audio_learn.web.uploads'`.

- [ ] **Step 3: Create the helpers**

```python
# src/hubed_audio_learn/web/uploads.py
"""Validation and saving for uploaded documents and referenced URLs."""
from __future__ import annotations

import os
from pathlib import Path

ALLOWED_EXTS = {".pdf", ".md", ".txt", ".rst"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB per file
MAX_FILES = 10


class UploadError(Exception):
    """Raised when an upload fails validation."""


def sanitize_filename(name: str) -> str:
    """Strip any directory components, keeping just the base name."""
    return os.path.basename(name.replace("\\", "/")).strip()


def split_urls(raw: str) -> tuple[list[str], list[str]]:
    """Split newline/whitespace-separated text into (valid, invalid) URL lists."""
    valid: list[str] = []
    invalid: list[str] = []
    for line in raw.replace(",", "\n").splitlines():
        token = line.strip()
        if not token:
            continue
        if token.startswith(("http://", "https://")):
            valid.append(token)
        else:
            invalid.append(token)
    return valid, invalid


def save_upload(*, filename: str, data: bytes, dest_dir: Path) -> str:
    """Validate and write one upload. Returns the saved absolute path as a str.

    Raises UploadError on a disallowed extension or oversize file.
    """
    safe = sanitize_filename(filename)
    if not safe:
        raise UploadError("empty filename")
    if Path(safe).suffix.lower() not in ALLOWED_EXTS:
        raise UploadError(
            f"unsupported file type {Path(safe).suffix!r}; "
            f"allowed: {', '.join(sorted(ALLOWED_EXTS))}")
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadError(
            f"{safe} is too large ({len(data)} bytes; max {MAX_UPLOAD_BYTES})")
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / safe
    out.write_bytes(data)
    return str(out)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/web/test_uploads.py -v`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add src/hubed_audio_learn/web/uploads.py tests/web/test_uploads.py
git commit -m "feat: add upload and URL validation helpers"
```

---

## Task 4: Scoping-chat prompt files

**Files:**
- Create: `src/hubed_audio_learn/prompts/scoping_system.txt`
- Create: `src/hubed_audio_learn/prompts/brief_extract.txt`

(No test — these are data files loaded and exercised by Task 5.)

- [ ] **Step 1: Create `scoping_system.txt`**

```text
You are a scoping assistant for an educational podcast generator. Your job in this
conversation is to help the user decide exactly what a single episode should cover,
before any audio is generated.

Be concise and concrete. Ask one focused question at a time when something is unclear
(audience, desired depth, angle, what to include or leave out). Do not write the
script or the episode here — only help nail down the scope.

You have tools available:
- Use the Read tool to read the user's uploaded documents at the paths listed below.
- Use WebFetch to fetch the referenced URLs and WebSearch to look things up.
When you reference a document or page, say briefly what you found so the user can react.

When the user signals they are ready (e.g. "generate", "go", "that's enough"), tell
them you'll summarize the scope into a brief for confirmation.
```

- [ ] **Step 2: Create `brief_extract.txt`**

```text
Summarize the conversation above into a single scope brief for an educational podcast
episode. Output ONLY a JSON object (no prose, no markdown fence) with exactly these keys:

{
  "topic": "<short episode topic>",
  "angle": "<the specific framing or thesis to take>",
  "audience": "<who it is for and their assumed background>",
  "depth": "<how technical and how deep to go>",
  "must_cover": ["<points that must appear>"],
  "exclude": ["<things explicitly out of scope>"],
  "sources": ["<uploaded document names and URLs to lean on>"],
  "length": "<one of: short, medium, long>"
}

Base every field on what was actually discussed. If the conversation did not settle a
field, choose a sensible default consistent with the topic. "length" MUST be exactly
one of short, medium, or long.
```

- [ ] **Step 3: Commit**

```bash
git add src/hubed_audio_learn/prompts/scoping_system.txt src/hubed_audio_learn/prompts/brief_extract.txt
git commit -m "feat: add scoping-chat and brief-extraction prompts"
```

---

## Task 5: `ScopingChat` service + `render_brief`

**Files:**
- Create: `src/hubed_audio_learn/web/chat.py`
- Test: `tests/web/test_chat.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/web/test_chat.py
"""ScopingChat service tests (fake LLM, no real claude calls)."""
from __future__ import annotations

import json

import pytest

from hubed_audio_learn.schemas import ScopeBrief
from hubed_audio_learn.web.chat import ScopingChat, render_brief


class FakeLLM:
    """Records the last prompt/tools and returns scripted replies in order."""
    name = "fake"

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def generate(self, prompt, *, allowed_tools=None, timeout_seconds=600):
        self.calls.append({"prompt": prompt, "tools": list(allowed_tools or [])})
        return self._replies.pop(0)


def test_reply_assembles_prompt_with_context():
    llm = FakeLLM(["Sure, who's the audience?"])
    chat = ScopingChat(llm)
    out = chat.reply(
        transcript=[{"role": "user", "content": "Kalman filters"},
                    {"role": "assistant", "content": "Got it."}],
        doc_paths=["/data/uploads/x/paper.pdf"],
        urls=["https://example.com"],
        user_message="focus on intuition",
    )
    assert out == "Sure, who's the audience?"
    prompt = llm.calls[0]["prompt"]
    assert "/data/uploads/x/paper.pdf" in prompt      # doc path listed
    assert "https://example.com" in prompt            # url listed
    assert "Kalman filters" in prompt                  # prior turn present
    assert "focus on intuition" in prompt              # new message present
    assert llm.calls[0]["tools"] == ["WebFetch", "WebSearch", "Read"]


def test_summarize_to_brief_parses_json():
    brief_json = json.dumps({
        "topic": "Kalman filters", "angle": "intuition first",
        "audience": "ML engineers", "depth": "intermediate",
        "must_cover": ["predict/update"], "exclude": ["derivation"],
        "sources": ["paper.pdf"], "length": "medium"})
    llm = FakeLLM([brief_json])
    chat = ScopingChat(llm)
    brief = chat.summarize_to_brief(
        transcript=[{"role": "user", "content": "Kalman filters"}],
        doc_paths=[], urls=[])
    assert isinstance(brief, ScopeBrief)
    assert brief.length == "medium"
    assert brief.must_cover == ["predict/update"]


def test_summarize_retries_once_on_bad_json():
    good = json.dumps({"topic": "t", "angle": "a", "audience": "x", "depth": "d",
                       "must_cover": [], "exclude": [], "sources": [],
                       "length": "short"})
    llm = FakeLLM(["not json at all", good])
    chat = ScopingChat(llm)
    brief = chat.summarize_to_brief(transcript=[{"role": "user", "content": "t"}],
                                    doc_paths=[], urls=[])
    assert brief.topic == "t"
    assert len(llm.calls) == 2


def test_summarize_raises_after_two_failures():
    llm = FakeLLM(["nope", "still nope"])
    chat = ScopingChat(llm)
    with pytest.raises(RuntimeError):
        chat.summarize_to_brief(transcript=[{"role": "user", "content": "t"}],
                                doc_paths=[], urls=[])


def test_render_brief_produces_markdown():
    brief = ScopeBrief(topic="Kalman filters", angle="intuition first",
                       audience="ML engineers", depth="intermediate",
                       must_cover=["predict/update"], exclude=["derivation"],
                       sources=["paper.pdf"], length="medium")
    text = render_brief(brief)
    assert "Kalman filters" in text
    assert "predict/update" in text
    assert "derivation" in text
    assert "ML engineers" in text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/web/test_chat.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'hubed_audio_learn.web.chat'`.

- [ ] **Step 3: Create the service**

```python
# src/hubed_audio_learn/web/chat.py
"""Open-ended scoping chat: transcript replay over the single-shot LLM provider."""
from __future__ import annotations

import json
from importlib import resources

from pydantic import ValidationError

from hubed_audio_learn.providers.llm.base import LLMProvider
from hubed_audio_learn.schemas import ScopeBrief

_CHAT_TOOLS = ["WebFetch", "WebSearch", "Read"]


def _load_prompt(name: str) -> str:
    return (resources.files("hubed_audio_learn.prompts")
            .joinpath(name).read_text(encoding="utf-8"))


def _context_block(doc_paths: list[str], urls: list[str]) -> list[str]:
    parts: list[str] = []
    if doc_paths:
        parts.append("Uploaded documents (read with the Read tool):")
        parts.extend(f"  - {p}" for p in doc_paths)
    if urls:
        parts.append("Referenced URLs (fetch with WebFetch as needed):")
        parts.extend(f"  - {u}" for u in urls)
    return parts


def _render_transcript(transcript: list[dict]) -> list[str]:
    lines: list[str] = []
    for msg in transcript:
        speaker = "User" if msg["role"] == "user" else "Assistant"
        lines.append(f"{speaker}: {msg['content']}")
    return lines


def render_brief(brief: ScopeBrief) -> str:
    """Render a ScopeBrief into the markdown prompt fed to the pipeline."""
    lines = [
        f"# {brief.topic}",
        "",
        f"**Angle:** {brief.angle}",
        f"**Audience:** {brief.audience}",
        f"**Depth:** {brief.depth}",
        f"**Target length:** {brief.length}",
    ]
    if brief.must_cover:
        lines.append("\n## Must cover")
        lines.extend(f"- {item}" for item in brief.must_cover)
    if brief.exclude:
        lines.append("\n## Out of scope")
        lines.extend(f"- {item}" for item in brief.exclude)
    if brief.sources:
        lines.append("\n## Sources to lean on")
        lines.extend(f"- {item}" for item in brief.sources)
    return "\n".join(lines)


class ScopingChat:
    """Drives one chat turn and the final brief summary."""

    def __init__(self, llm: LLMProvider, *, timeout_seconds: int = 600):
        self._llm = llm
        self._timeout = timeout_seconds

    def reply(self, *, transcript: list[dict], doc_paths: list[str],
              urls: list[str], user_message: str) -> str:
        parts = [_load_prompt("scoping_system.txt"), ""]
        parts.extend(_context_block(doc_paths, urls))
        parts.append("")
        parts.append("--- Conversation so far ---")
        parts.extend(_render_transcript(transcript))
        parts.append(f"User: {user_message}")
        parts.append("Assistant:")
        prompt = "\n".join(parts)
        return self._llm.generate(prompt, allowed_tools=_CHAT_TOOLS,
                                  timeout_seconds=self._timeout)

    def summarize_to_brief(self, *, transcript: list[dict],
                           doc_paths: list[str], urls: list[str]) -> ScopeBrief:
        base = ["--- Conversation so far ---"]
        base.extend(_render_transcript(transcript))
        base.append("")
        base.extend(_context_block(doc_paths, urls))
        base.append("")
        base.append(_load_prompt("brief_extract.txt"))
        prompt = "\n".join(base)

        last_error = ""
        for attempt in range(2):
            text = prompt if attempt == 0 else (
                prompt + "\n\nYour previous reply was not valid JSON:\n"
                + last_error + "\nReturn ONLY the corrected JSON object.")
            raw = self._llm.generate(text, timeout_seconds=self._timeout)
            try:
                return ScopeBrief.model_validate(json.loads(raw))
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = str(exc)
        raise RuntimeError(f"brief extraction failed after 2 attempts: {last_error}")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/web/test_chat.py -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add src/hubed_audio_learn/web/chat.py tests/web/test_chat.py
git commit -m "feat: add ScopingChat service and brief renderer"
```

---

## Task 6: Wire `app.state.llm` in the app factory

**Files:**
- Modify: `src/hubed_audio_learn/web/app.py`

- [ ] **Step 1: Build the LLM provider in `create_app`**

In `src/hubed_audio_learn/web/app.py`, add this import near the other provider/web imports at the top:

```python
from hubed_audio_learn.providers.llm import load_llm_provider
```

Inside `create_app`, after `templates = _templates()`, add:

```python
    llm = load_llm_provider(cfg.llm_provider, claude_bin=cfg.claude_bin)
```

and after `app.state.templates = templates`, add:

```python
    app.state.llm = llm
```

- [ ] **Step 2: Register the drafts router (placeholder import will be filled in Task 7)**

Leave the router registration for Task 7 (the module does not exist yet). Do not add it now.

- [ ] **Step 3: Verify the app still imports and existing web tests pass**

Run: `.venv/bin/pytest tests/web/ -v`
Expected: PASS (all existing web tests; `load_llm_provider("claude")` succeeds).

- [ ] **Step 4: Commit**

```bash
git add src/hubed_audio_learn/web/app.py
git commit -m "feat: expose LLM provider on app.state for the scoping chat"
```

---

## Task 7: Draft routes + remove the quick path

**Files:**
- Create: `src/hubed_audio_learn/web/routes/drafts.py`
- Modify: `src/hubed_audio_learn/web/routes/pages.py` (remove `GET /new`)
- Modify: `src/hubed_audio_learn/web/routes/jobs.py` (remove `POST /jobs`)
- Modify: `src/hubed_audio_learn/web/app.py` (register drafts router)
- Test: `tests/web/test_drafts.py` (full coverage in Task 9; a minimal smoke import here)

This task wires routes against templates created in Task 8. To keep steps testable, create the templates referenced here as part of Task 8 *before* running the Task 9 route tests. Within this task we only verify the module imports and registers.

- [ ] **Step 1: Create the drafts router**

```python
# src/hubed_audio_learn/web/routes/drafts.py
"""New-episode inputs, the scoping chat, and the brief → job handoff."""
from __future__ import annotations

import json

from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

from hubed_audio_learn.schemas import ScopeBrief
from hubed_audio_learn.web.chat import ScopingChat, render_brief
from hubed_audio_learn.web.routes.pages import _guard
from hubed_audio_learn.web.uploads import (MAX_FILES, UploadError, save_upload,
                                           split_urls)

router = APIRouter()

_VALID_LENGTHS = {"s", "m", "l"}
_LENGTH_WORD = {"s": "short", "m": "medium", "l": "long"}


def _chat(request: Request) -> ScopingChat:
    cfg = request.app.state.cfg
    return ScopingChat(request.app.state.llm,
                       timeout_seconds=cfg.claude_timeout_seconds)


@router.get("/new", response_class=HTMLResponse)
def new_form(request: Request):
    redirect = _guard(request)
    if redirect:
        return redirect
    return request.app.state.templates.TemplateResponse(request, "new.html",
                                                        {"error": None})


@router.post("/drafts")
async def create_draft(request: Request, topic: str = Form(""),
                       length: str = Form("m"), urls: str = Form(""),
                       files: list[UploadFile] = File(default=[])):
    redirect = _guard(request)
    if redirect:
        return redirect
    topic = topic.strip()
    templates = request.app.state.templates
    if not topic:
        return templates.TemplateResponse(
            request, "new.html", {"error": "Topic is required."}, status_code=400)
    if length not in _VALID_LENGTHS:
        length = "m"

    real_files = [f for f in files if f.filename]
    if len(real_files) > MAX_FILES:
        return templates.TemplateResponse(
            request, "new.html",
            {"error": f"Too many files (max {MAX_FILES})."}, status_code=400)

    store = request.app.state.store
    cfg = request.app.state.cfg
    # Create the draft first so uploads land in its directory.
    valid_urls, invalid_urls = split_urls(urls)
    if invalid_urls:
        return templates.TemplateResponse(
            request, "new.html",
            {"error": "These URLs must start with http:// or https:// — "
                      + ", ".join(invalid_urls)}, status_code=400)

    draft_id = store.create_draft(topic=topic, length=length, urls=valid_urls)
    dest = Path(cfg.ui_data_dir) / "uploads" / draft_id
    saved: list[str] = []
    try:
        for f in real_files:
            data = await f.read()
            saved.append(save_upload(filename=f.filename, data=data, dest_dir=dest))
    except UploadError as exc:
        return templates.TemplateResponse(
            request, "new.html", {"error": str(exc)}, status_code=400)
    if saved:
        # persist doc_paths now that files are written
        with store._conn() as c:  # noqa: SLF001 - store is in-process
            c.execute("UPDATE drafts SET doc_paths = ? WHERE id = ?",
                      (json.dumps(saved), draft_id))
    return RedirectResponse(f"/drafts/{draft_id}", status_code=302)


@router.get("/drafts/{draft_id}", response_class=HTMLResponse)
def chat_page(request: Request, draft_id: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    draft = request.app.state.store.get_draft(draft_id)
    if draft is None:
        return HTMLResponse("Not found", status_code=404)
    transcript = json.loads(draft["transcript"])
    brief = json.loads(draft["brief"]) if draft["brief"] else None
    return request.app.state.templates.TemplateResponse(
        request, "chat.html",
        {"draft": draft, "transcript": transcript, "brief": brief})


@router.post("/drafts/{draft_id}/messages", response_class=HTMLResponse)
def post_message(request: Request, draft_id: str, message: str = Form(...)):
    redirect = _guard(request)
    if redirect:
        return redirect
    store = request.app.state.store
    draft = store.get_draft(draft_id)
    if draft is None:
        return HTMLResponse("Not found", status_code=404)
    message = message.strip()
    if not message:
        return HTMLResponse("", status_code=204)
    transcript = json.loads(draft["transcript"])
    doc_paths = json.loads(draft["doc_paths"])
    urls = json.loads(draft["urls"])
    try:
        reply = _chat(request).reply(transcript=transcript, doc_paths=doc_paths,
                                     urls=urls, user_message=message)
        error = None
    except Exception as exc:  # noqa: BLE001 - surface any turn failure inline
        reply = None
        error = f"{type(exc).__name__}: {exc}"
    store.append_message(draft_id, role="user", content=message)
    if reply is not None:
        store.append_message(draft_id, role="assistant", content=reply)
    return request.app.state.templates.TemplateResponse(
        request, "_message.html",
        {"user_message": message, "assistant_message": reply, "error": error})


@router.post("/drafts/{draft_id}/brief", response_class=HTMLResponse)
def make_brief(request: Request, draft_id: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    store = request.app.state.store
    draft = store.get_draft(draft_id)
    if draft is None:
        return HTMLResponse("Not found", status_code=404)
    transcript = json.loads(draft["transcript"])
    doc_paths = json.loads(draft["doc_paths"])
    urls = json.loads(draft["urls"])
    try:
        brief = _chat(request).summarize_to_brief(
            transcript=transcript, doc_paths=doc_paths, urls=urls)
    except Exception as exc:  # noqa: BLE001
        return request.app.state.templates.TemplateResponse(
            request, "_brief.html",
            {"draft_id": draft_id, "brief": None,
             "error": f"Could not build a brief: {exc}"})
    store.set_brief(draft_id, brief=brief.model_dump())
    return request.app.state.templates.TemplateResponse(
        request, "_brief.html",
        {"draft_id": draft_id, "brief": brief.model_dump(), "error": None})


@router.post("/drafts/{draft_id}/generate")
def generate(request: Request, draft_id: str):
    redirect = _guard(request)
    if redirect:
        return redirect
    store = request.app.state.store
    cfg = request.app.state.cfg
    draft = store.get_draft(draft_id)
    if draft is None or not draft["brief"]:
        return HTMLResponse("No brief to generate from", status_code=400)
    brief = ScopeBrief.model_validate(json.loads(draft["brief"]))
    job_id = store.create_job(
        topic=brief.topic, prompt=render_brief(brief), length=draft["length"],
        mode="podcast", provider_llm=cfg.llm_provider, provider_tts=cfg.tts_provider,
        doc_paths=json.loads(draft["doc_paths"]))
    store.mark_submitted(draft_id)
    request.app.state.worker.enqueue(job_id)
    return RedirectResponse(f"/jobs/{job_id}", status_code=302)
```

- [ ] **Step 2: Remove `GET /new` from `pages.py`**

In `src/hubed_audio_learn/web/routes/pages.py`, delete the entire `new_form` handler (the `@router.get("/new", ...)` function). The drafts router now owns `/new`.

- [ ] **Step 3: Remove the quick `POST /jobs` from `jobs.py`**

In `src/hubed_audio_learn/web/routes/jobs.py`, delete the entire `create_job` handler (the `@router.post("/jobs")` function) and the now-unused `_VALID_LENGTHS` constant. Keep `job_status`, `cancel_job`, and `job_events`. Remove `Form` from the imports if it is no longer referenced.

- [ ] **Step 4: Register the drafts router in `app.py`**

In `src/hubed_audio_learn/web/app.py`, alongside the other `app.include_router(...)` calls, add:

```python
    from hubed_audio_learn.web.routes import drafts as drafts_routes
    app.include_router(drafts_routes.router)
```

- [ ] **Step 5: Verify import/registration (templates land in Task 8)**

Run: `.venv/bin/python -c "from hubed_audio_learn.web.app import create_app; from hubed_audio_learn.config import Config; create_app(Config(), start_worker=False)"`
Expected: no error (app builds and routers register).

- [ ] **Step 6: Commit**

```bash
git add src/hubed_audio_learn/web/routes/drafts.py src/hubed_audio_learn/web/routes/pages.py src/hubed_audio_learn/web/routes/jobs.py src/hubed_audio_learn/web/app.py
git commit -m "feat: add draft routes and remove quick generate path"
```

---

## Task 8: Templates

**Files:**
- Modify: `src/hubed_audio_learn/web/templates/new.html`
- Create: `src/hubed_audio_learn/web/templates/chat.html`
- Create: `src/hubed_audio_learn/web/templates/_message.html`
- Create: `src/hubed_audio_learn/web/templates/_brief.html`

(Templates are verified by the Task 9 route tests. Confirm `base.html` already loads htmx — the existing job-status page uses SSE/htmx; if htmx is not present in `base.html`, add the htmx `<script>` to `base.html`'s `<head>`.)

- [ ] **Step 1: Rework `new.html`**

```html
{% extends "base.html" %}
{% block content %}
<h1>New episode</h1>
{% if error %}<p class="error">{{ error }}</p>{% endif %}
<form method="post" action="/drafts" enctype="multipart/form-data">
  <label for="topic">Topic</label>
  <textarea id="topic" name="topic" rows="2" required
            placeholder="e.g. Kalman filters"></textarea>

  <label for="length">Length</label>
  <select id="length" name="length">
    <option value="s">Short</option>
    <option value="m" selected>Medium</option>
    <option value="l">Long</option>
  </select>

  <label for="files">Documents (PDF, Markdown, text, rst)</label>
  <input id="files" name="files" type="file" multiple
         accept=".pdf,.md,.txt,.rst">

  <label for="urls">Reference URLs (one per line)</label>
  <textarea id="urls" name="urls" rows="3"
            placeholder="https://example.com/article"></textarea>

  <button type="submit">Start scoping chat →</button>
</form>
{% endblock %}
```

- [ ] **Step 2: Create `chat.html`**

```html
{% extends "base.html" %}
{% block content %}
<h1>Scope: {{ draft.topic }}</h1>
<p><a href="/new">← start over</a></p>

<div id="transcript">
  {% for msg in transcript %}
    {% if msg.role == "user" %}
      <div class="msg user"><strong>You:</strong> {{ msg.content }}</div>
    {% else %}
      <div class="msg assistant"><strong>Claude:</strong> {{ msg.content }}</div>
    {% endif %}
  {% endfor %}
</div>

<form hx-post="/drafts/{{ draft.id }}/messages"
      hx-target="#transcript" hx-swap="beforeend"
      hx-on::after-request="this.reset()">
  <textarea name="message" rows="2" required
            placeholder="Tell Claude what to focus on…"></textarea>
  <button type="submit">Send</button>
  <span class="htmx-indicator">…thinking</span>
</form>

<div id="brief-panel">
  {% if brief %}{% include "_brief.html" %}{% endif %}
</div>
<form hx-post="/drafts/{{ draft.id }}/brief"
      hx-target="#brief-panel" hx-swap="innerHTML">
  <button type="submit">Generate brief →</button>
  <span class="htmx-indicator">…summarizing</span>
</form>
{% endblock %}
```

- [ ] **Step 3: Create `_message.html`**

```html
<div class="msg user"><strong>You:</strong> {{ user_message }}</div>
{% if assistant_message %}
<div class="msg assistant"><strong>Claude:</strong> {{ assistant_message }}</div>
{% endif %}
{% if error %}
<div class="msg error"><strong>Error:</strong> {{ error }} — try again.</div>
{% endif %}
```

- [ ] **Step 4: Create `_brief.html`**

```html
{% if error %}
<p class="error">{{ error }}</p>
{% elif brief %}
<div class="brief">
  <h2>Brief</h2>
  <p><strong>Topic:</strong> {{ brief.topic }}</p>
  <p><strong>Angle:</strong> {{ brief.angle }}</p>
  <p><strong>Audience:</strong> {{ brief.audience }}</p>
  <p><strong>Depth:</strong> {{ brief.depth }}</p>
  <p><strong>Length:</strong> {{ brief.length }}</p>
  {% if brief.must_cover %}
  <p><strong>Must cover:</strong></p>
  <ul>{% for item in brief.must_cover %}<li>{{ item }}</li>{% endfor %}</ul>
  {% endif %}
  {% if brief.exclude %}
  <p><strong>Out of scope:</strong></p>
  <ul>{% for item in brief.exclude %}<li>{{ item }}</li>{% endfor %}</ul>
  {% endif %}
  {% if brief.sources %}
  <p><strong>Sources:</strong></p>
  <ul>{% for item in brief.sources %}<li>{{ item }}</li>{% endfor %}</ul>
  {% endif %}
  <form method="post" action="/drafts/{{ draft_id }}/generate">
    <button type="submit">Confirm &amp; Generate</button>
  </form>
</div>
{% endif %}
```

- [ ] **Step 5: Verify the app renders `/new`**

Run: `.venv/bin/pytest tests/web/test_pages.py -v`
Expected: PASS (existing page tests; `/new` now served by the drafts router still renders for an authenticated client). If a page test asserted the old `action="/jobs"`, update it to `action="/drafts"`.

- [ ] **Step 6: Commit**

```bash
git add src/hubed_audio_learn/web/templates/
git commit -m "feat: scoping-chat templates (new form, chat, message, brief)"
```

---

## Task 9: Draft route tests + fix job tests

**Files:**
- Create: `tests/web/test_drafts.py`
- Modify: `tests/web/test_jobs.py`

- [ ] **Step 1: Write the draft route tests**

```python
# tests/web/test_drafts.py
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
    assert "What's the audience?" in r.text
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
    assert "Error" in r.text
    # user message still recorded; no assistant message
    transcript = json.loads(client.app.state.store.get_draft(draft_id)["transcript"])
    assert [m["role"] for m in transcript] == ["user"]


def test_draft_routes_require_auth(tmp_path, seeded_output_dir):
    cfg = Config(output_dir=seeded_output_dir, work_dir=tmp_path / "work",
                 ui_password="s3cret", ui_data_dir=tmp_path / "data")
    app = create_app(cfg, secret="test-secret", start_worker=False)
    with TestClient(app) as c:  # no login
        r = c.get("/new", follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["location"].endswith("/login")
```

- [ ] **Step 2: Run the draft tests to verify they pass**

Run: `.venv/bin/pytest tests/web/test_drafts.py -v`
Expected: PASS (8 tests).

- [ ] **Step 3: Fix `test_jobs.py` for the removed quick path**

The old `POST /jobs` no longer exists. Replace the job-creating helper in `tests/web/test_jobs.py` so status/cancel tests create a job via the store directly. Replace the whole file body below the imports/`client` fixture with:

```python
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
```

Delete `test_create_job_redirects_to_status` and `test_create_job_requires_topic` (the route is gone).

- [ ] **Step 4: Run the full suite**

Run: `.venv/bin/pytest`
Expected: PASS — the prior 99 tests minus the 2 removed job tests, plus the new brief/store/uploads/chat/draft tests. Report the final count.

- [ ] **Step 5: Commit**

```bash
git add tests/web/test_drafts.py tests/web/test_jobs.py
git commit -m "test: cover draft flow and adjust job tests for removed quick path"
```

---

## Task 10: Manual smoke + docs

**Files:**
- Modify: `CLAUDE.md` (Status / Next step), `docs/superpowers/specs/2026-06-06-scoping-chat-and-inputs-design.md` (flip Status to "implemented")

- [ ] **Step 1: Manual smoke (local)**

```bash
.venv/bin/python -m hubed_audio_learn.web
```
In the browser (http://127.0.0.1:8080, password `Test`): go to `/new`, enter a topic, upload a small `.md`, add a URL, start the chat, send a message, click **Generate brief**, confirm, and verify it redirects to a running job. Stop the server when done.

- [ ] **Step 2: Update the spec status**

In `docs/superpowers/specs/2026-06-06-scoping-chat-and-inputs-design.md`, change the Status line from `draft (awaiting user review before implementation planning)` to `implemented`.

- [ ] **Step 3: Update `CLAUDE.md`**

Update the **Status** and **Next step** sections of `CLAUDE.md` to note the scoping-chat + document/URL inputs feature landed (web UI now goes `/new` → inputs → scoping chat → brief → generate), and report the new test count.

- [ ] **Step 4: Commit**

```bash
git add CLAUDE.md docs/superpowers/specs/2026-06-06-scoping-chat-and-inputs-design.md
git commit -m "docs: mark scoping-chat feature implemented"
```

---

## Notes for the implementer

- Run everything with the project venv: `.venv/bin/pytest`, `.venv/bin/python`. The CLI binary is `.venv/bin/audio-learn`.
- `claude --print` is never called in tests — always inject a fake on `app.state.llm` or pass a fake `LLMProvider` to `ScopingChat`.
- htmx is already used by the job-status page; if `base.html` lacks the htmx `<script>`, add it once in `base.html`.
- The pipeline, worker, SSE, and media routes are intentionally untouched — the brief feeds the existing `create_job` → `run_pipeline` path via the `prompt` and `doc_paths` arguments.
- `store._conn()` is used directly once in `create_draft`'s upload-path update for brevity; if you prefer, add a `set_doc_paths(draft_id, paths)` method to `JobStore` and call that instead (cleaner, optional).
