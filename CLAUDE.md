# hubed-audio-learn

A standalone learning-artifact generator. Given a topic, documents, or a prompt, it researches the subject and produces either a two-host conversational podcast (MP3 + interactive HTML player with synced slides) or a printable PDF primer. Public repo, MIT-licensed, English-only in v1.

## Status

**Phase 1 validated live; web UI + VibeVoice OSS-TTS landed and merged to `main`.** The full podcast pipeline runs end-to-end (research → outline → script → tts → html_render → package). Three things work against live providers now: Claude (LLM via `claude --print`), Gemini (TTS, the shipped default), and an opt-in **VibeVoice** OSS-TTS path that renders on a separate GPU box ("the Spark") over HTTP with ASR-measured slide-sync timing. A **web UI** (Starlette + htmx + SSE, launched with `python -m hubed_audio_learn.web`) wraps the pipeline for phone/laptop use. **129 unit tests pass** (`pytest`); live provider/e2e tests stay gated behind the `provider`/`e2e` markers.

**Scoping-chat + document/URL inputs (branch `worktree-feat+scoping-chat`, 2026-06-06, not yet merged):** the web UI's new-episode flow now goes `/new` → attach documents (PDF/md/txt/rst) and reference URLs → an **open-ended scoping chat** with Claude (live `Read`/`WebFetch`/`WebSearch`) → Claude summarizes the conversation into a confirmable **brief** → generate. This replaces the old one-shot "topic → generate" path (`POST /jobs` removed). New pieces: `web/routes/drafts.py`, `web/chat.py` (`ScopingChat`), `web/uploads.py`, `schemas/brief.py` (`ScopeBrief`), prompts `scoping_system.txt`/`brief_extract.txt`, a `drafts` table in `web/store.py`. Design: [docs/superpowers/specs/2026-06-06-scoping-chat-and-inputs-design.md](docs/superpowers/specs/2026-06-06-scoping-chat-and-inputs-design.md); plan: [docs/superpowers/plans/2026-06-06-scoping-chat-and-inputs.md](docs/superpowers/plans/2026-06-06-scoping-chat-and-inputs.md). Live end-to-end chat→generate not yet run by ear.

Latest work (2026-06-05): combined the web-UI and VibeVoice branches, fixed `pipeline/runner.py` so the web pipeline drives VibeVoice correctly (engine-aware voice stamping + Spark URLs), and validated the whole path live on a Mac — a Claude+VibeVoice episode generated through the web UI (`output/2026-06-05-bayes-theorem-in-one-minute.*`). Design / plan / runbook: [docs/superpowers/specs/2026-06-05-basement-deployment-design.md](docs/superpowers/specs/2026-06-05-basement-deployment-design.md), [docs/superpowers/plans/2026-06-05-basement-deployment.md](docs/superpowers/plans/2026-06-05-basement-deployment.md), [docs/deploy-basement.md](docs/deploy-basement.md). The original Phase 1 plan is at [docs/superpowers/plans/2026-05-24-phase1-mvp.md](docs/superpowers/plans/2026-05-24-phase1-mvp.md).

## Canonical reference

The authoritative design document is [docs/superpowers/specs/2026-05-23-hubed-audio-learn-design.md](docs/superpowers/specs/2026-05-23-hubed-audio-learn-design.md). Read it before doing anything else in this repo — it covers architecture, data contracts, components, providers, CLI surface, error handling, testing, and the Phase 1 / Phase 2 split.

## Quick orientation for new Claude sessions

- **Language:** Python (CLI tool + library).
- **Package name:** `hubed-audio-learn` (PyPI); module: `hubed_audio_learn`; CLI binary: `audio-learn`.
- **Default providers:** Claude (LLM, via `claude --print`) + Gemini 2.5 native audio (TTS).
- **Opt-in OSS TTS (implemented):** **VibeVoice** running on the DGX Spark, reached over HTTP (`VIBEVOICE_URL`/`VIBEVOICE_ASR_URL`); render at `:8100`, ASR-measured timing at `:8200`. Selected via `TTS_PROVIDER=vibevoice`. Spark voice clips are named `alex`/`sam` — set `HOST_A_VOICE`/`HOST_B_VOICE` to those (Gemini voice names cause HTTP 422). Opt-in OSS *LLM* (OpenAI-compatible endpoint) is designed but deferred.
- **Output:** drops files into a configurable directory (`OUTPUT_DIR`, default `./output/`). For the basement deployment the delivery decision is **web-UI-only** (browse/play through the served UI), not a synced folder.
- **Optional local web UI** (Starlette, `python -m hubed_audio_learn.web`) for phone/laptop use, intended **tailnet-only** via Tailscale serve. Still no RSS feed, no wiki coupling, no video.

## Phase 1 MVP scope

The first shipping version is intentionally narrow — see the spec's "MVP cut" section. Roughly:

- `research.py` (Claude path only) → `outline.py` → `script.py` → `tts.py` (Gemini only) → `html_render.py` → `package.py`
- CLI: `audio-learn podcast <input...> [--length s|m|l]` plus `version` and `doctor`
- Unit tests only; real-provider tests gated behind a marker
- README, `.env.example`, one working example

Phase 1 success criterion: from a fresh checkout, `pip install -e .`, set `GEMINI_API_KEY`, run `audio-learn podcast "Kalman filters" --length medium`, and end up with a synced MP3 + HTML in the output dir that plays correctly with audio↔slide sync working.

## Related project

`hubed-wiki` (separate private repo at `~/Documents/projects/hubed-wiki`) is the user's existing Claude-powered knowledge base. The two projects intentionally do not share code; the design rationale for separation is in the spec under "Background and motivation".

## Next step

`main` is **39 commits ahead of `origin/main` and not yet pushed** (this is the public repo `0xhubed/hubed-audio-learn` — confirm with the user before pushing). Immediate steps:

1. **Push `main` to origin** (after user go-ahead).
2. **Deploy on the basement Ubuntu box** following [docs/deploy-basement.md](docs/deploy-basement.md): venv + authenticated `claude` CLI + `ffmpeg`; `.env` with `LLM_PROVIDER=claude`, `TTS_PROVIDER=vibevoice`, the Spark's Tailscale URLs (`VIBEVOICE_URL=http://100.104.221.46:8100`, `VIBEVOICE_ASR_URL=…:8200`), `HOST_A_VOICE=alex` / `HOST_B_VOICE=sam`, and a `UI_PASSWORD`; then run `python -m hubed_audio_learn.web` in tmux behind `tailscale serve` (tailnet-only).

Validated artifacts worth a listen (drums-gone check): `output/2026-06-05-bayes-theorem-in-one-minute.*` (web-UI run) and `out-vibevoice/2026-06-05-kalman-filters.*` (full episode, `cfg_scale=1.6`/`ddpm_steps=25`, music-free). Branch `feat/web-ui` is fully merged into `main` and can be deleted.

Open code-review findings are tracked in [docs/review-2026-05-24.md](docs/review-2026-05-24.md). The High/cheap items #1 (`.envrc` gitignore), #3 (Claude markdown-fence stripping), #5 (no-clobber on re-run), and #9 (UTF-8 subprocess encoding) are **done**. Remaining deferred items: #2 (`</script>` escaping in the HTML template), #4 (Gemini response guards), #6 (fragile silence-detection timing — now superseded by VibeVoice ASR-measured timing on the OSS path, still present on the Gemini path), #7 (script↔outline referential integrity), #8 (`audio_duration_estimate_seconds` mislabel), #10 (fragile HTML `src` rewrite).
