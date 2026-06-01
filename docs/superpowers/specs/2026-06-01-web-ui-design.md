# hubed-audio-learn — Web UI design

**Date:** 2026-06-01
**Status:** Approved, pending implementation plan
**Related:** [Phase 1 design](2026-05-23-hubed-audio-learn-design.md), [Phase 1 plan](../plans/2026-05-24-phase1-mvp.md)

## Summary

A self-hosted web app for browsing past learning-artifact requests and creating
new ones. It runs as a FastAPI server on an Ubuntu box, is reached from a phone
or MacBook over Tailscale, and **orchestrates** the existing generation pipeline
(calling out to Gemini/Claude or, later, a DGX Spark) rather than re-implementing
it. This effort builds the **UI shell that wires only what exists today**
(podcast mode, Claude+Gemini path, topic/prompt input); not-yet-built pipeline
features (OSS provider path, explainer mode, document upload) appear as disabled
"coming soon" controls and light up as they are built.

This effort also folds in a fix for a known bug: HTML players copied to Google
Drive (or any sandboxed mobile preview) cannot play their audio because the
player references the MP3 by a relative sibling path. The fix is a
**self-contained HTML** output with the audio embedded as a base64 data URI.

## Goals

- Browse all past episodes (including ones generated before this UI existed) with
  topic, date, length, duration, providers, and status.
- Create a new request from a full-control form and watch it run live.
- Play an episode in-app with working audio + synced slides on a phone.
- Produce a single self-contained HTML file that plays anywhere, including
  Google Drive mobile preview.
- Keep the generation pipeline untouched and the execution backend swappable.

## Non-goals

- Building the OSS provider path, explainer mode, or document-upload *pipeline*
  features (their UI controls ship disabled).
- Multi-user accounts or roles (single shared password only).
- Replacing the CLI — the CLI remains the primary scripting interface; the web
  app is an additional surface over the same pipeline functions.
- Real-time collaborative editing, RSS, or any public content hosting.

## Decisions (from brainstorming)

| Question | Decision |
| --- | --- |
| Where the UI is used | Web app on an Ubuntu server, reached via Tailscale from phone/Mac |
| Where the pipeline runs | Server **orchestrates**; model lives elsewhere (DGX Spark or API). Backend swappable. |
| Access control | Funnel + a shared password (default to `tailscale serve` / tailnet-only) |
| Create-form scope | Full control (all knobs visible) |
| UI vs. pipeline features | **UI shell now, wire what exists**; OSS/explainer/upload disabled "coming soon" |
| Stack | FastAPI + Jinja + HTMX, SQLite job store, in-process worker (Approach A) |

## Architecture

```
┌─ Tailscale (serve = tailnet, or funnel = public + password) ─┐
│                                                              │
│   FastAPI app (Ubuntu)                                       │
│   ├── Auth: shared-password (login form → signed cookie)     │
│   ├── Pages (Jinja + HTMX):                                  │
│   │     /            browse past episodes (cards)            │
│   │     /new         full-control create form               │
│   │     /jobs/{id}   live status + stage progress + logs     │
│   │     /episode/{id} in-app player (slide sync)            │
│   ├── API: POST /jobs, GET /jobs/{id}/events (SSE), media    │
│   ├── Job store: SQLite (jobs table)                         │
│   └── Worker: single background task, runs the pipeline:     │
│         research→outline→script→tts→html_render→package      │
│            │                                                 │
│            └── calls OUT to Gemini/Claude OR DGX Spark ──────┼──▶ model
│                                                              │
│   OUTPUT_DIR (synced folder)  ◀── self-contained .html+.mp3  │
└──────────────────────────────────────────────────────────────┘
```

The web app is a new package, `hubed_audio_learn.web`, that depends on the
existing `pipeline` and `schemas` packages. It does not modify pipeline
behavior except for the self-contained HTML output in `package.py`.

### Component boundaries

- **`web/app.py`** — FastAPI app factory, route registration, middleware wiring.
- **`web/auth.py`** — shared-password login, signed session cookie, route guard.
  Depends on: `UI_PASSWORD` env var. Used by: every page/API route.
- **`web/store.py`** — SQLite job store. CRUD + status transitions + manifest
  backfill. Pure data layer; no FastAPI imports. Used by: routes and worker.
- **`web/worker.py`** — single-consumer background job runner. Pulls `queued`
  jobs, calls the existing `run_*` stage functions, updates the job row per
  stage, captures logs. Depends on: `store`, `pipeline.*`, provider config.
- **`web/routes/`** — page and API handlers (browse, new, jobs, episode, media).
  Thin; delegate to `store` and `worker`.
- **`web/templates/`** — Jinja templates (base layout + pages). HTMX for live
  updates. Reuses the existing player template for `/episode/{id}`.

Each unit is independently testable: `store` with a temp SQLite file, `worker`
with monkeypatched stage functions, `auth` with crafted requests.

## Job model & lifecycle

A **job** is one generation request.

```
queued → running → done
                 ↘ failed
running → interrupted   (on server restart while running)
```

- The worker processes **one job at a time** (single background consumer). Serial
  execution keeps resource use predictable and avoids concurrent model calls.
- Per-stage progress is recorded as the pipeline advances through
  `research → outline → script → tts → html_render → package`. The worker hooks
  `StageLogger` boundaries to update `current_stage` and append log lines.
- On startup, any job still marked `running` is set to `interrupted` — an honest
  state, not silently lost. Interrupted/failed jobs can be re-submitted.
- A job may be **cancelled** while `queued` or `running`; cancellation sets a flag
  the worker checks at stage boundaries and stops at the next boundary.

## Data model

SQLite, single file (default `<data_dir>/jobs.db`; `data_dir` configurable,
defaults alongside `OUTPUT_DIR`).

```sql
CREATE TABLE jobs (
  id            TEXT PRIMARY KEY,   -- uuid4
  created_at    TEXT NOT NULL,      -- ISO8601
  updated_at    TEXT NOT NULL,
  status        TEXT NOT NULL,      -- queued|running|done|failed|interrupted|cancelled
  current_stage TEXT,               -- research|outline|script|tts|html_render|package|null
  error         TEXT,               -- failure message, null otherwise
  -- request inputs:
  topic         TEXT,
  prompt        TEXT,
  length        TEXT NOT NULL,      -- s|m|l
  mode          TEXT NOT NULL DEFAULT 'podcast',
  provider_llm  TEXT,
  provider_tts  TEXT,
  doc_paths     TEXT,               -- JSON array of saved upload paths (later)
  -- results:
  base            TEXT,             -- <date>-<slug>; links to OUTPUT_DIR files
  manifest        TEXT,             -- JSON snapshot of the manifest
  stage_durations TEXT              -- JSON {stage: seconds}
);
```

The browse list reads from `jobs`. On startup a **backfill** scans
`OUTPUT_DIR/*.manifest.json` and inserts any episode not already present
(status `done`, `base` derived from the manifest filename), so pre-existing
episodes (e.g. the Kalman one) appear immediately. Backfill is idempotent keyed
on `base`.

## Pages & routes

| Route | Method | Purpose |
| --- | --- | --- |
| `/` | GET | Browse: episode cards from `jobs`; in-progress jobs show a live progress strip. |
| `/new` | GET | Full-control create form. |
| `/jobs` | POST | Create a `queued` job from the form; redirect to its status page. |
| `/jobs/{id}` | GET | Live status: stage progress, streamed logs, elapsed time, cancel button; auto-links to player on completion. |
| `/jobs/{id}/events` | GET | SSE stream of stage transitions + log lines. |
| `/jobs/{id}/cancel` | POST | Request cancellation. |
| `/episode/{id}` | GET | In-app player (slide sync), download links. |
| `/media/{id}/audio` | GET | Streams the MP3 with HTTP range support (phone seeking). |
| `/media/{id}/{artifact}` | GET | Download MP3 / self-contained HTML / transcript. |
| `/login`, `/logout` | GET/POST | Shared-password auth. |

### Create form (full control)

- **Topic / prompt** — textarea (active).
- **Length** — short / medium / long (active).
- **Mode** — podcast (active); explainer (disabled, "coming soon").
- **Provider path** — Claude + Gemini (active); OSS / DGX Spark (disabled, "coming soon").
- **Voices** — disabled ("coming soon").
- **Documents** — upload control (disabled by default; the research stage already
  accepts doc paths, so this may be wired if cheap, otherwise stubbed).

Disabled controls render with a visible "coming soon" affordance so the full
shape is present and each lights up as its pipeline feature is built.

## Auth

- Single shared password from `UI_PASSWORD` (required when Funnel is used; the app
  refuses to start exposed without it).
- **Login form → signed session cookie** (itsdangerous-style signing) rather than
  HTTP Basic, because Basic re-prompts awkwardly on mobile.
- All routes except `/login` and static assets are behind a guard middleware.
- Constant-time password comparison.
- Default deployment guidance is `tailscale serve` (tailnet-only); the password is
  the second layer for when Funnel exposes a public link.

## Self-contained HTML (Drive bug fix)

**Bug:** `package.py` rewrites the player's audio reference to a relative sibling
path (`src="<base>.mp3"`). In Google Drive's mobile preview (and similar sandboxed
viewers) there is no sibling directory to resolve against, so the player cannot
load the audio; the MP3 only plays when opened directly via Drive's native player.

**Fix:** add a **self-contained HTML** artifact where the audio is embedded as a
`data:audio/mpeg;base64,...` URI. The single file plays in Drive, Obsidian, email,
and offline. A ~6.7 MB MP3 yields ~9 MB of base64 — acceptable for one episode.

- `package.py` produces the self-contained HTML as the primary synced artifact.
- The existing two-file output may remain for desktop/local use if desired, but the
  self-contained file is what the synced-folder/phone flow relies on.
- The in-app `/episode/{id}` player does **not** embed audio; it streams via
  `/media/{id}/audio` with range support for efficient seeking.

## Live progress

- **SSE**: `GET /jobs/{id}/events` streams stage transitions and log lines. One-way,
  simple, works cleanly through Tailscale, and HTMX has native SSE support.
- The status page subscribes via HTMX SSE; if the stream drops it falls back to
  periodic polling of `/jobs/{id}`.

## Error handling

- Stage failure → job `failed`, `error` populated with a concise message; the
  status page shows it and offers re-submit.
- Missing provider config / credentials → job fails fast at the first stage that
  needs them, with a clear message (mirrors `doctor`).
- Server restart mid-job → `running` jobs become `interrupted` on startup.
- Exposed (Funnel) without `UI_PASSWORD` → app refuses to start.
- Media route for a missing/incomplete artifact → 404 with a friendly message.

## Testing

Unit tests (no live model calls; pipeline e2e stays behind the existing
`provider`/`e2e` markers):

- **store**: CRUD, every status transition, idempotent manifest backfill.
- **worker**: full job lifecycle with **monkeypatched stage functions** (fake
  pipeline) — verifies stage progression, durations, failure → `failed`,
  cancellation at a boundary, restart → `interrupted`.
- **auth**: rejects missing/wrong password; accepts correct; cookie round-trip;
  refuses exposed start without `UI_PASSWORD`.
- **self-contained HTML**: embedded base64 decodes back to the original MP3 bytes;
  the output contains no external audio `src`.
- **media**: range requests return correct partial content.

## Deployment

- `systemd` unit running `uvicorn hubed_audio_learn.web.app:app`.
- Default: `tailscale serve` (tailnet-only). Public link: `tailscale funnel` plus
  `UI_PASSWORD` set.
- New env/config: `UI_PASSWORD`, optional `UI_DATA_DIR` (SQLite location),
  optional `UI_HOST`/`UI_PORT`.
- README section covering install of web extras, env setup, and the
  serve-vs-funnel choice.

## Dependencies (new)

`fastapi`, `uvicorn`, `jinja2` (already present for templates), `python-multipart`
(form/upload), `itsdangerous` (cookie signing). HTMX shipped as a static asset (no
build step). Grouped under an optional `[web]` extra so the core CLI install stays
lean.

## Open items deferred to later builds

- Wiring OSS / DGX Spark provider path, explainer mode, and document upload to
  their (currently disabled) controls.
- Multiple concurrent workers (only if generation throughput ever needs it).
- Authenticated download links / per-episode sharing.
