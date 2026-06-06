# Scoping Chat & Document/URL Inputs — Design

- **Status:** implemented (branch `worktree-feat+scoping-chat`, 2026-06-06)
- **Date:** 2026-06-06
- **Owner:** Daniel Huber
- **Repo:** `hubed-audio-learn`
- **Builds on:** [2026-06-01-web-ui-design.md](2026-06-01-web-ui-design.md)

## Summary

Two related additions to the web UI:

1. **Richer inputs** on the new-episode form: upload documents (PDF / Markdown / text / reStructuredText) and reference website URLs, in addition to the topic.
2. **An open-ended scoping chat** with Claude that runs *before* generation. The user converses freely with Claude — which can read the uploaded documents and browse the web live — to refine exactly what the episode should cover. When the user is satisfied, Claude condenses the conversation into a structured **brief**, the user confirms it, and only then does the existing generation pipeline run.

This chat-first flow **replaces** the current one-shot "topic → generate" path. The generation pipeline itself (research → outline → script → tts → html_render → package) and its SSE progress UI are unchanged; the brief is handed to it as the existing `prompt` input.

## Motivation

Today the web UI only collects a topic and a length, then immediately generates. There is no way to attach source material or steer scope, so the only lever on quality is the topic string. The research stage already supports document extraction and web research — the capability exists but is unreachable from the UI. Adding inputs plus a short scoping conversation lets the user lock down angle, audience, depth, and what to include/exclude before committing to a multi-minute generation run.

## Background: what already exists

`pipeline/research.py` already:

- Extracts text from `.pdf` / `.md` / `.txt` / `.rst` documents (`_extract_doc_text`).
- Accepts `user_doc_paths: list[Path]` and threads them through `runner.py` and the `doc_paths` column in `web/store.py`.
- Performs web research with the `WebFetch` / `WebSearch` / `Read` tools.

So the backend plumbing for documents and web research exists. The gap this design fills is the **web-UI surface** (file upload, URL field, the chat) — not the research engine.

The LLM provider (`providers/llm/claude.py`) is single-shot: `generate(prompt, *, allowed_tools, timeout_seconds)` shells out to `claude --print`. This design uses it as-is; multi-turn is achieved by replaying the transcript into one prompt per turn. **No LLM provider interface change.**

## Goals

- Let the user attach documents and URLs to a new episode from the web UI.
- Provide an open-ended chat with Claude (live document + web access) to refine scope before generation.
- Produce a reviewable, structured brief from the conversation and feed it to the existing pipeline.
- Stay within the project's "Claude via the CLI" design — no new LLM API key, no new heavy dependency.
- Keep the unit-test suite green and follow the existing web-UI testing patterns.

## Non-goals

- Token streaming of chat replies (turns are blocking with a loading indicator; streaming is a possible later enhancement).
- A draft list / management UI (drafts are transient, reached by URL).
- Hand-editing the brief (confirm-only — see Decisions).
- Multi-user / concurrency beyond the existing single-consumer worker model.
- Multilingual output (English only, consistent with the project).
- New upload types beyond the four the extractor already supports.

## Decisions (locked during brainstorming)

1. **Chat depth:** open-ended assistant. The user drives the conversation and says "generate" when ready (could be turn one).
2. **Handoff:** Claude **summarizes** the conversation into a structured brief, shown for confirmation. Not the raw transcript.
3. **Brief editing:** confirm-only, not hand-editable. (A future enhancement could make it editable.)
4. **Chat tools:** live — Claude can `Read` uploaded documents and use `WebFetch` / `WebSearch` mid-chat.
5. **Flow placement:** replace the quick "topic → generate" path entirely. One path: inputs → chat → brief → generate.
6. **Implementation:** transcript-replay over the existing single-shot `claude --print` provider with a new `drafts` table. (Rejected: CLI session streaming, and the Anthropic API / Agent SDK — both over-scoped and against the CLI design.)

## Architecture

A **draft** is the pre-generation workspace: it holds the inputs, the chat transcript, and the final brief. It lives in a new `drafts` table, separate from `jobs` (different lifecycle). A draft becomes a normal `job` only when the user confirms the brief; from that point the existing job/worker/pipeline path is unchanged.

```
GET /new                     inputs form (topic, length, files, URLs)
  └─ POST /drafts            save uploads, create draft  ─────────────┐
GET /drafts/{id}             chat page (transcript + composer)        │
  ├─ POST /drafts/{id}/messages   one chat turn → message partial     │ draft
  ├─ POST /drafts/{id}/brief      summarize transcript → ScopeBrief   │ lifecycle
  └─ POST /drafts/{id}/generate   confirm → create_job → enqueue ─────┘
GET /jobs/{id}               existing status page + SSE (unchanged)
```

### Components

| Component | Kind | Responsibility |
|---|---|---|
| `web/routes/drafts.py` | new router | the six routes above; auth-guarded like all routes |
| `web/chat.py` | new service | `ScopingChat.reply(draft)` (assemble prompt, call `llm.generate`), `summarize_to_brief(draft) -> ScopeBrief`, `render_brief(brief) -> str` |
| `schemas/brief.py` | new schema | `ScopeBrief` pydantic model |
| `prompts/scoping_system.txt` | new prompt | system prompt for the scoping assistant |
| `prompts/brief_extract.txt` | new prompt | instructs Claude to emit a `ScopeBrief` JSON object only |
| `web/store.py` | changed | `drafts` table + `create_draft` / `get_draft` / `append_message` / `set_brief` / `mark_submitted` |
| `web/templates/new.html` | reworked | topic, length, multi-file upload, URL textarea |
| `web/templates/chat.html` | new | transcript + composer + Generate button |
| `web/templates/_message.html` | new | single user/assistant message partial (htmx swap target) |
| `web/templates/_brief.html` | new | brief confirmation panel |
| `web/routes/jobs.py` | changed | remove the old quick `POST /jobs`; keep status / cancel / events |

### `drafts` table

| column | type | purpose |
|---|---|---|
| `id` | TEXT PK | uuid hex |
| `created_at` / `updated_at` | REAL | timestamps |
| `topic` | TEXT | from the form |
| `length` | TEXT | `s` / `m` / `l` |
| `doc_paths` | TEXT (JSON) | saved upload paths |
| `urls` | TEXT (JSON) | referenced URLs |
| `transcript` | TEXT (JSON) | list of `{role, content, ts}` |
| `brief` | TEXT (JSON) | `ScopeBrief`, nullable until generated |
| `status` | TEXT | `open` → `briefed` → `submitted` |

### `ScopeBrief` schema (`schemas/brief.py`)

```python
class ScopeBrief(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str
    angle: str                       # the specific framing/thesis
    audience: str                    # who it's for / assumed background
    depth: str                       # how technical / how deep
    must_cover: list[str] = []       # points that must appear
    exclude: list[str] = []          # explicitly out of scope
    sources: list[str] = []          # uploaded doc names + URLs to lean on
    length: Literal["short", "medium", "long"]
```

## Data flow

1. **`GET /new`** renders the inputs form.
2. **`POST /drafts`** (multipart): validate + save each upload to `ui_data_dir/uploads/<draft_id>/<filename>`; validate URLs; `create_draft(...)`; redirect to `/drafts/{id}`.
3. **Chat page** shows the transcript and a composer. Each user message → **`POST /drafts/{id}/messages`**:
   - `ScopingChat.reply` builds one prompt: `scoping_system.txt` + a block listing uploaded document paths (readable via `Read`) and referenced URLs (fetchable via `WebFetch`) + the conversation so far + the new user message.
   - Calls `llm.generate(prompt, allowed_tools=["WebFetch","WebSearch","Read"], timeout_seconds=cfg.claude_timeout_seconds)`.
   - Appends `{user}` and `{assistant}` to `transcript`; returns the `_message.html` partial for the new exchange. A loading indicator is shown while the (blocking) turn runs.
4. **`POST /drafts/{id}/brief`** (the Generate button): `summarize_to_brief` feeds the transcript + `brief_extract.txt`, expects a `ScopeBrief` JSON object, validates it (one retry on parse failure, mirroring `research.py`), stores it (`status='briefed'`), and renders `_brief.html`.
5. **`POST /drafts/{id}/generate`** (Confirm & Generate): `render_brief` turns the `ScopeBrief` into a markdown prompt (topic, angle, audience, depth, must-cover, exclusions, sources); `store.create_job(topic=brief.topic, prompt=<rendered>, length=draft.length, mode="podcast", provider_llm=cfg.llm_provider, provider_tts=cfg.tts_provider, doc_paths=draft.doc_paths)` (provider labels from config so an active VibeVoice/other TTS is recorded correctly); `mark_submitted`; `worker.enqueue`; redirect to `/jobs/{id}`. The pipeline and SSE are untouched.

### Prompt assembly (one chat turn)

```
<scoping_system.txt>

Uploaded documents (read with the Read tool):
  - /…/uploads/<id>/paper.pdf
Referenced URLs (fetch with WebFetch as needed):
  - https://…

--- Conversation so far ---
User: …
Assistant: …
User: <new message>
Assistant:
```

## Error handling

| Case | Behaviour |
|---|---|
| Chat turn errors / times out | inline error bubble in the chat; transcript preserved; user retries. Timeout = `cfg.claude_timeout_seconds`. |
| Brief JSON won't parse (after 1 retry) | error shown in the confirm panel; user can keep chatting and retry Generate. |
| Upload with unsupported extension or over size cap | form re-rendered with a field error; nothing saved. |
| URL not `http(s)` | flagged in the form; valid URLs kept. |
| Draft id not found | 404. |
| Unauthenticated | existing `_guard` redirect to `/login`, same as all routes. |

Constraints: uploads restricted to `.pdf` / `.md` / `.txt` / `.rst`; a per-file size cap (e.g. 25 MB) and a per-draft file-count cap. Filenames are sanitized before being written under the per-draft upload directory.

## Testing

Mirrors the existing web-UI test patterns; the suite stays green (currently 99 passing).

**Unit:**
- draft store CRUD (`create_draft` / `get_draft` / `append_message` / `set_brief` / `mark_submitted`);
- `ScopingChat.reply` prompt assembly with a **fake LLM** — asserts the system prompt, document paths, URLs, and transcript ordering all appear;
- `summarize_to_brief` — valid JSON, and bad-then-good retry;
- `ScopeBrief` validation (rejects extra fields, enforces `length` literal);
- upload extension + size validation; URL validation;
- `render_brief` → markdown prompt;
- draft → job handoff passes the correct `topic` / `prompt` / `doc_paths`.

**Route (Starlette `TestClient`):**
- `/new` renders;
- `POST /drafts` with a multipart file creates a draft and writes the file;
- `POST /drafts/{id}/messages` appends and returns the partial (fake provider);
- `POST /drafts/{id}/brief` then `/generate` creates a job;
- auth guard enforced on all new routes.

Live provider / e2e tests stay behind the existing `provider` / `e2e` markers.

## Open questions / future enhancements

- Token streaming of chat replies (Approach B from brainstorming) — deferred.
- Hand-editable brief before confirm — deferred.
- Draft cleanup / expiry for abandoned drafts and their uploaded files — out of scope for v1; revisit if disk usage matters.
- Reusing chat-gathered web sources to shortcut the pipeline's research stage — deferred; the pipeline re-runs research from the brief for now.
