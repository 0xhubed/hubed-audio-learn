# VibeVoice OSS TTS provider — design

**Date:** 2026-06-02
**Status:** Approved (brainstorming complete; ready for implementation plan)
**Scope:** CLI / library only. No web-UI changes. New work branches off `main`.

## Background and motivation

The validated Kalman-filters episode was produced with **Claude (LLM) + Gemini
(TTS)**. The longer-term goal is to run `hubed-audio-learn` entirely on the
user's own hardware with open-source models. This is **step one** of that
migration: swap the TTS engine to an open-source model and compare audio quality
against the Gemini baseline, holding everything else constant.

The chosen OSS model is **VibeVoice-Large (~7B)**, Microsoft's multi-speaker
podcast-style TTS. It runs on the user's **DGX Spark** (GB10 Blackwell, aarch64,
CUDA 13). The `hubed-audio-learn` repo runs on a **separate Ubuntu server** on the
same LAN. (A later, separate sub-project swaps the LLM to an OSS model such as
Gemma; it is out of scope here.)

Spark model setup is documented separately in
[docs/spark-vibevoice-setup.md](../../spark-vibevoice-setup.md).

## Goal and success criterion

Produce an **apples-to-apples** A/B: render the *exact same* saved Kalman
`script.json` through VibeVoice and through Gemini, changing only the TTS engine.

Success: from the Ubuntu server, with the Spark server running,
`audio-learn retts <kalman-script.json> --tts vibevoice` produces a parallel
MP3 + self-contained synced-slide HTML whose words and slides match the Gemini
version, differing only in voice. The user can play both side by side and judge.

## Architecture

```
Ubuntu server (this repo)                    DGX Spark (GPU)
┌─────────────────────────────┐              ┌────────────────────────────┐
│ CLI pipeline                 │   HTTP       │ vibevoice inference server │
│  └ VibeVoiceTTSProvider ─────┼──── POST ───▶│  ├ loads VibeVoice-Large   │
│     (HTTP client)            │   /render    │  ├ voice registry          │
│  └ _audio.py (shared):       │◀── WAV ──────┤  │   name → reference .wav  │
│     timing + mp3 encode      │              │  └ returns one WAV stream  │
└─────────────────────────────┘              └────────────────────────────┘
```

The server is intentionally dumb: transcript + voice names in, one audio stream
out. **Timing recovery and MP3 encoding stay on the client**, identical to the
Gemini path, so the only variable in the comparison is the model's raw audio.

## Components

### 1. Shared audio module — `providers/tts/_audio.py` (new)

Pure refactor (DRY). Move `_recover_turn_timings` and `_pcm_to_mp3` out of
`gemini.py` into `_audio.py`, unchanged. Both providers import them. Existing
Gemini behavior and tests are unaffected.

- `_recover_turn_timings(audio, sample_rate, num_turns, fallback_char_counts)` —
  silence-detection split (librosa) with character-proportional fallback.
- `_pcm_to_mp3(pcm_int16, sample_rate)` — pydub/ffmpeg MP3 encode at 96k.

### 2. VibeVoice provider — `providers/tts/vibevoice.py` (new)

`VibeVoiceTTSProvider(TTSProvider)`, `name = "vibevoice"`, implementing
`render(script) -> (mp3_bytes, Timing)`:

1. Build the request body from `script.turns` (speaker A/B + text) and resolve
   voice clip names from `script.host_a.voice_id` / `host_b.voice_id`
   (`"vibevoice:alex"` → `"alex"`).
2. `POST {VIBEVOICE_URL}/render` with a configurable timeout.
3. On non-200 / connection error / missing-voice, raise a clear `RuntimeError`
   naming the URL and cause.
4. Decode the returned WAV to an int16 PCM array.
5. `timing = _recover_turn_timings(pcm_float, sample_rate, len(turns), char_counts)`.
6. `mp3 = _pcm_to_mp3(pcm_int16, sample_rate)`.
7. Return `(mp3, timing)`.

Dependency: `requests` (or stdlib `urllib`) for the HTTP call — chosen at
implementation time; prefer stdlib to avoid a new dependency if practical.

### 3. Reference Spark server — `serving/vibevoice_server/` (new, deployed to Spark)

A small, self-contained inference server shipped in the repo and **run on the
Spark** (not imported by the rest of the package). Versioned with the client so
the contract stays in sync.

- Loads VibeVoice-Large with `attn_implementation="sdpa"` (flash-attn unavailable
  on sm_121 / aarch64).
- Holds a voice registry mapping name → reference `.wav` path (e.g. from a
  `~/voices/` dir or a small config).
- `POST /render` — request:
  ```json
  {"turns": [{"speaker": "A", "text": "..."}],
   "voices": {"A": "alex", "B": "sam"},
   "cfg_scale": 1.3}
  ```
  Renders the whole dialogue in one pass; responds with `audio/wav`
  (24 kHz mono PCM WAV).
- `GET /health` — `{"status":"ok","model":"VibeVoice-Large","voices":[...]}`
  so the provider can fail fast with a clear message.

The server has its own minimal requirements (torch cu130, the VibeVoice repo, a
web framework); it is **not** installed by `pip install -e ".[...]"` on the
Ubuntu server. Its README documents deployment on the Spark.

### 4. Config — `config.py` (modified)

New / changed fields:

| Env var | Default | Meaning |
|---|---|---|
| `TTS_PROVIDER` | `gemini` | set to `vibevoice` to use the OSS path |
| `VIBEVOICE_URL` | `http://localhost:8200` | Spark server base URL |
| `VIBEVOICE_TIMEOUT_SECONDS` | `900` | whole-episode generation is slow |
| `HOST_A_VOICE` | (existing) | now a clip name (e.g. `alex`), not `Charon` |
| `HOST_B_VOICE` | (existing) | now a clip name (e.g. `sam`) |

`load_tts_provider` gains a `vibevoice` case constructing the provider from
`VIBEVOICE_URL` + timeout.

### 5. CLI — `retts` subcommand (new)

```bash
audio-learn retts <script.json> --tts <provider> [--out DIR]
```

Runs **tts → html_render → package** against an existing `script.json` (skipping
research/outline/script), producing a parallel MP3 + self-contained HTML in
`--out` (default: alongside the input). Reuses `run_tts`, `run_html_render`,
`run_package`. No web server involved — output files are opened/played directly.

This is the comparison harness and is also generally useful for re-rendering any
past episode with a different voice or engine.

## Data flow (the A/B run)

1. `audio-learn retts .work/f613a38bd8/script.json --tts gemini --out ./out-gemini`
   (or reuse the existing validated artifacts).
2. `audio-learn retts .work/f613a38bd8/script.json --tts vibevoice --out ./out-vibevoice`.
3. Both runs: provider returns audio → shared timing recovery → shared MP3
   encode → `html_render` builds the synced player → `package` writes
   self-contained HTML.
4. User plays `out-gemini/*.html` and `out-vibevoice/*.html` side by side.

## Error handling

- Spark unreachable / timeout → `RuntimeError` naming `VIBEVOICE_URL`; the CLI
  surfaces it and exits non-zero. No partial artifacts written.
- Unknown voice name → server returns 4xx with the message; provider raises
  naming the missing voice.
- Silence detection yields the wrong number of segments → existing
  character-proportional fallback (shared with Gemini) keeps slides roughly
  synced rather than failing.
- `retts` with a malformed / missing `script.json` → clear validation error.

## Testing

- **`_audio.py`:** existing Gemini timing/MP3 unit tests move here unchanged and
  stay green (proves the refactor is behavior-preserving).
- **`vibevoice.py`:** unit test with a **mocked HTTP endpoint** returning a canned
  24 kHz WAV. Asserts: correct request shape (turns, voice names), WAV decode,
  timing recovery, MP3 output. No Spark required — runs in CI.
- **`retts`:** unit test with a fake TTS provider, asserting the three stages run
  and the expected files appear in `--out`.
- **Live (`provider`-marked, skipped by default):** hits a real `VIBEVOICE_URL`
  and asserts a non-empty MP3 + per-turn timing. Run manually with the Spark up.

## Out of scope

- OSS LLM swap (Gemma etc.) — separate sub-project.
- Web-UI integration of provider selection — the existing `feat/web-ui` work is
  untouched; provider choice here is via CLI/env only.
- Voice-library management UI, multilingual support, streaming responses.

## Deliverables summary

| Deliverable | Location | Runs on |
|---|---|---|
| Shared audio helpers | `providers/tts/_audio.py` | Ubuntu |
| VibeVoice provider | `providers/tts/vibevoice.py` | Ubuntu |
| Config fields + wiring | `config.py` | Ubuntu |
| `retts` subcommand | `cli.py` | Ubuntu |
| Reference inference server | `serving/vibevoice_server/` | Spark |
| Spark setup guide | `docs/spark-vibevoice-setup.md` (done) | Spark |
