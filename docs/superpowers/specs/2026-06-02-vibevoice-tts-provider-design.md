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

Success: from the Ubuntu server, with the Spark servers running,
`audio-learn retts <kalman-script.json> --tts vibevoice` produces a parallel
MP3 + self-contained synced-slide HTML whose words and slides match the Gemini
version, with **accurate per-turn slide-sync** and differing only in voice. The
user can play both side by side and judge.

## Timing decision (key design choice)

Gemini returns one continuous stream and we *guess* per-turn offsets via
silence-detection. For VibeVoice we instead **measure** the offsets with a second
model: render the audio with VibeVoice-Large, then run **VibeVoice-ASR** over that
audio to get timestamped (and diarized) segments, then align those segments back
to the known script turns. This was chosen over silence-detection because
silence-split is fragile (review item #6) and synced slides are the product's core
differentiator — accurate sync matters. The alignment step is **TTS-agnostic**, so
it is reusable for any future OSS TTS (Dia, Higgs, …). Silence/char-proportional
timing is retained only as a graceful fallback when ASR is unavailable.

## Architecture

```
Ubuntu server (this repo)                 DGX Spark (GPU)
┌──────────────────────────────┐          ┌─────────────────────────────────┐
│ CLI pipeline                 │          │ [A] vibevoice TTS server        │
│  └ VibeVoiceTTSProvider      │          │     loads VibeVoice-Large       │
│     1. POST /render ─────────┼── HTTP ─▶│     voice registry name→.wav    │
│                              │◀─ WAV ───┤     POST /render → WAV          │
│     2. POST audio to ASR ────┼── HTTP ─▶│ [B] VibeVoice-ASR endpoint      │
│                              │◀─ segs ──┤     (vLLM, OpenAI-compatible)   │
│     3. align segs→turns      │          │     audio → [{start,end,text,   │
│        (in-repo, tested)     │          │              speaker}]          │
│     4. _audio.py: mp3 encode │          └─────────────────────────────────┘
│        + fallback timing     │
└──────────────────────────────┘
```

The Spark hosts two model endpoints. The repo orchestrates: render, transcribe,
**align in-repo**, encode. Putting alignment in the repo (not on the Spark) keeps
the trickiest new logic unit-testable in CI with canned ASR output.

## Components

### 1. Shared audio module — `providers/tts/_audio.py` (new)

Pure refactor (DRY). Move `_recover_turn_timings` and `_pcm_to_mp3` out of
`gemini.py` into `_audio.py`, unchanged. Both providers import them. Existing
Gemini behavior and tests are unaffected.

- `_recover_turn_timings(audio, sample_rate, num_turns, fallback_char_counts)` —
  silence-detection split with character-proportional fallback. Used by Gemini,
  and by VibeVoice **only as a fallback** when ASR is unavailable.
- `_pcm_to_mp3(pcm_int16, sample_rate)` — pydub/ffmpeg MP3 encode at 96k.

### 2. Alignment module — `providers/tts/_align.py` (new)

`align_segments_to_turns(segments, turns) -> Timing`. Inputs: ordered ASR
segments `[{start, end, text, speaker?}]` and the ordered script `turns` (known
text). Output: a `Timing` with one `start_seconds` per turn.

Algorithm: both sequences are ordered and the turn texts are known ground truth,
so walk them in parallel, matching each turn to the ASR segment(s) covering its
text (normalize whitespace/case; accumulate ASR segments until the turn's text is
covered). Assign the turn's `start_seconds` from the first covering segment.
Handles ASR splitting one turn into several segments or merging short turns.
Returns a confidence signal; on low confidence the caller falls back to
`_recover_turn_timings`. This is the most error-prone new logic → covered by
unit tests with hand-written ASR fixtures.

### 3. VibeVoice provider — `providers/tts/vibevoice.py` (new)

`VibeVoiceTTSProvider(TTSProvider)`, `name = "vibevoice"`, implementing
`render(script) -> (mp3_bytes, Timing)`:

1. Build the render request from `script.turns` (speaker A/B + text) and resolve
   voice clip names from `script.host_a.voice_id` / `host_b.voice_id`
   (`"vibevoice:alex"` → `"alex"`).
2. `POST {VIBEVOICE_URL}/render` → WAV bytes (whole dialogue, one pass).
3. `POST {VIBEVOICE_ASR_URL}` with that audio → timestamped segments.
4. `timing = align_segments_to_turns(segments, script.turns)`; if ASR/alignment
   fails or confidence is low, fall back to `_recover_turn_timings`.
5. `mp3 = _pcm_to_mp3(pcm_int16, sample_rate)`.
6. Return `(mp3, timing)`.

On any non-200 / connection error, raise a clear `RuntimeError` naming the URL
and cause. Dependency: prefer stdlib `urllib` over adding `requests`; decided at
implementation time.

### 4. Reference Spark TTS server — `serving/vibevoice_server/` (new, on Spark)

Self-contained inference server shipped in-repo, **run on the Spark** (not
imported by the package). Versioned with the client so the contract stays in sync.

- Loads VibeVoice-Large with `attn_implementation="sdpa"` (flash-attn unavailable
  on sm_121 / aarch64).
- Voice registry mapping name → reference `.wav` (e.g. a `~/voices/` dir).
- `POST /render` — request:
  ```json
  {"turns": [{"speaker": "A", "text": "..."}],
   "voices": {"A": "alex", "B": "sam"},
   "cfg_scale": 1.3}
  ```
  Renders the whole dialogue; responds `audio/wav` (24 kHz mono PCM).
- `GET /health` — `{"status":"ok","model":"VibeVoice-Large","voices":[...]}`.

The server has its own minimal requirements (torch cu130, the VibeVoice repo, a
web framework); it is **not** installed by `pip install -e ".[...]"` on the Ubuntu
server. Its README documents Spark deployment.

### 5. VibeVoice-ASR endpoint — on the Spark (vLLM)

VibeVoice-ASR runs via vLLM's OpenAI-compatible server (per the official
`vibevoice-vllm-asr` path) and is reached at `VIBEVOICE_ASR_URL`. The provider
posts the rendered audio and expects timestamped segments (with speaker labels
when available). No new in-repo server code — the repo is a client. The exact
request/response shape is pinned during implementation against the running vLLM
endpoint and documented in the Spark setup guide.

### 6. Config — `config.py` (modified)

| Env var | Default | Meaning |
|---|---|---|
| `TTS_PROVIDER` | `gemini` | set to `vibevoice` for the OSS path |
| `VIBEVOICE_URL` | `http://localhost:8200` | Spark TTS render server |
| `VIBEVOICE_ASR_URL` | `http://localhost:8201/v1` | Spark VibeVoice-ASR (vLLM) endpoint |
| `VIBEVOICE_TIMEOUT_SECONDS` | `900` | whole-episode generation is slow |
| `HOST_A_VOICE` | (existing) | now a clip name (e.g. `alex`), not `Charon` |
| `HOST_B_VOICE` | (existing) | now a clip name (e.g. `sam`) |

`load_tts_provider` gains a `vibevoice` case constructing the provider from the
two URLs + timeout.

### 7. CLI — `retts` subcommand (new)

```bash
audio-learn retts <script.json> --tts <provider> [--out DIR]
```

Runs **tts → html_render → package** against an existing `script.json` (skipping
research/outline/script), producing a parallel MP3 + self-contained HTML in
`--out` (default: alongside the input). Reuses `run_tts`, `run_html_render`,
`run_package`. No web server involved — output files are opened/played directly.
Also generally useful for re-rendering any past episode with a different
voice/engine.

## Data flow (the A/B run)

1. `audio-learn retts .work/f613a38bd8/script.json --tts gemini --out ./out-gemini`
   (or reuse the existing validated artifacts).
2. `audio-learn retts .work/f613a38bd8/script.json --tts vibevoice --out ./out-vibevoice`
   → render (Spark TTS) → transcribe (Spark ASR) → align (in-repo) → mp3 →
   `html_render` builds the synced player → `package` writes self-contained HTML.
3. User plays `out-gemini/*.html` and `out-vibevoice/*.html` side by side: same
   words, same slides, only the voice (and timing method) differ.

## Error handling

- TTS server unreachable / timeout → `RuntimeError` naming `VIBEVOICE_URL`; CLI
  exits non-zero, no partial artifacts.
- ASR endpoint unreachable, errors, or returns unusable segments → log a warning
  and **fall back** to `_recover_turn_timings` so an episode still renders with
  approximate sync rather than failing.
- Alignment low-confidence (ASR text diverges from script) → same fallback.
- Unknown voice name → TTS server returns 4xx; provider raises naming the voice.
- `retts` with malformed / missing `script.json` → clear validation error.

## Testing

- **`_audio.py`:** existing Gemini timing/MP3 unit tests move here unchanged and
  stay green (proves the refactor is behavior-preserving).
- **`_align.py`:** unit tests with hand-written ASR-segment fixtures — clean
  1:1 case, ASR-splits-a-turn case, ASR-merges-turns case, and a divergent case
  that triggers the low-confidence fallback signal. No models needed.
- **`vibevoice.py`:** unit test with **mocked HTTP** for both `/render` (canned
  WAV) and the ASR endpoint (canned segments). Asserts request shapes, alignment
  wiring, MP3 output, and the ASR-down → fallback path. No Spark required.
- **`retts`:** unit test with a fake TTS provider, asserting the three stages run
  and expected files appear in `--out`.
- **Live (`provider`-marked, skipped by default):** hits real `VIBEVOICE_URL` +
  `VIBEVOICE_ASR_URL`; asserts non-empty MP3 + measured per-turn timing. Manual.

## Out of scope

- OSS LLM swap (Gemma etc.) — separate sub-project.
- Web-UI integration of provider selection — `feat/web-ui` untouched; provider
  choice here is via CLI/env only.
- Voice-library management UI, multilingual support, streaming responses.

## Deliverables summary

| Deliverable | Location | Runs on |
|---|---|---|
| Shared audio helpers | `providers/tts/_audio.py` | Ubuntu |
| Alignment (ASR→turns) | `providers/tts/_align.py` | Ubuntu |
| VibeVoice provider | `providers/tts/vibevoice.py` | Ubuntu |
| Config fields + wiring | `config.py` | Ubuntu |
| `retts` subcommand | `cli.py` | Ubuntu |
| Reference TTS server | `serving/vibevoice_server/` | Spark |
| VibeVoice-ASR (vLLM) | external endpoint, doc only | Spark |
| Spark setup guide | `docs/spark-vibevoice-setup.md` (update for ASR) | Spark |
